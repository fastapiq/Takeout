"""履约：商家接单出餐、楼栋波次打包、骑手接单签收。"""
from datetime import datetime, timedelta

from ..models import (
    AfterSale,
    DeliveryTask,
    Order,
    RiderScope,
    RiderShift,
    Shop,
    db,
    now,
)
from ..utils import BizError, gen_no, get_config_float, get_config_int, log_action, notify, notify_role


# ---------------------------------------------------------------- 商家
def merchant_accept(order, actor):
    if order.status != "paid":
        raise BizError("订单状态已变化，请刷新")
    shop = order.shop
    delay = slot_delay_now(shop)
    transition_kwargs = {}
    if delay > 0:
        transition_kwargs["eta_minutes"] = order.eta_minutes + delay
        transition_kwargs["expect_at"] = (order.expect_at or now()) + timedelta(minutes=delay)
    from .order_service import transition

    transition(order, "accepted", **transition_kwargs)
    notify(order.user_id, "商家已接单", f"{shop.name} 已接单，预计 {order.eta_minutes} 分钟送达", "info")
    log_action("商家接单", order.order_no, f"ETA {order.eta_minutes} 分钟", actor=actor)
    db.session.commit()
    if delay:
        notify(order.user_id, "出餐顺延", f"高峰期订单较多，预计送达顺延 {delay} 分钟", "warn")
        db.session.commit()
    return order


def slot_delay_now(shop):
    window_start = datetime.now().replace(second=0, microsecond=0)
    window_start = window_start - timedelta(minutes=window_start.minute % 10)
    count = Order.query.filter(
        Order.shop_id == shop.id,
        Order.accepted_at >= window_start,
        Order.status.in_(["accepted", "ready", "delivering", "signed"]),
    ).count()
    if shop.slot_limit and count >= shop.slot_limit:
        return 10 * (count - shop.slot_limit + 1)
    return 0


def merchant_reject(order, actor, reason):
    if order.status != "paid":
        raise BizError("订单状态已变化")
    from .order_service import release_stock, refund

    release_stock(order)
    order.status = "cancelled"
    order.cancel_reason = f"商家拒单：{reason}"
    order.cancel_by = "merchant"
    order.cancelled_at = now()
    if order.pay_no:
        refund(order, reason="商家拒单自动退款")
    notify(order.user_id, "商家已拒单", f"{order.order_no} 已取消并退款：{reason}", "warn")
    log_action("商家拒单", order.order_no, reason, actor=actor)
    db.session.commit()


def mark_ready(order, actor):
    if order.status != "accepted":
        raise BizError("仅已接单订单可标记出餐")
    order.status = "ready"
    order.ready_at = now()
    notify(order.user_id, "餐品已出餐", f"{order.order_no} 等待骑手取餐", "info")
    log_action("标记出餐", order.order_no, "", actor=actor)
    db.session.commit()
    # 出餐即触发同楼栋波次打包
    pack_wave(order.building_id)


# ---------------------------------------------------------------- 波次打包
def pack_wave(building_id, limit=None):
    """同楼栋、同时段的订单打包成一趟配送单，单趟上限默认 5 单。"""
    limit = limit or get_config_int("task_max_orders") or 5
    pending = (
        Order.query.filter_by(building_id=building_id, status="ready", task_id=None)
        .order_by(Order.ready_at.asc())
        .limit(limit)
        .all()
    )
    if not pending:
        return None
    wave = datetime.now().strftime("%H%M")
    task = DeliveryTask(
        task_no=gen_no("DT", 12),
        building_id=building_id,
        status="open",
        wave=wave,
        order_count=len(pending),
        distance_km=round(0.3 + 0.1 * len(pending), 1),
    )
    db.session.add(task)
    db.session.flush()
    for order in pending:
        order.task_id = task.id
    task.income = round(
        len(pending) * get_config_float("rider_unit_price")
        + _peak_subsidy(len(pending)),
        2,
    )
    db.session.commit()
    notify_role("rider", "新波次任务", f"{task.building.name} {len(pending)} 单待接，收入 {task.income:.2f} 元", "info")
    db.session.commit()
    return task


def _peak_subsidy(count):
    from .order_service import is_peak

    if is_peak():
        return count * get_config_float("peak_subsidy")
    return 0.0


# ---------------------------------------------------------------- 骑手
def rider_on_shift(rider):
    today = datetime.now().date()
    hm = datetime.now().strftime("%H:%M")
    return RiderShift.query.filter(
        RiderShift.rider_id == rider.id, RiderShift.work_date == today, RiderShift.start_time <= hm, RiderShift.end_time >= hm
    ).first()


def rider_building_ids(rider):
    return [s.building_id for s in RiderScope.query.filter_by(rider_id=rider.id).all()]


def rider_accept_task(task, rider):
    if task.status != "open":
        raise BizError("任务已被接走")
    if not rider_on_shift(rider):
        raise BizError("请先报名当前时段班次后再接单")
    if task.building_id not in rider_building_ids(rider):
        raise BizError("该任务超出你负责的楼栋范围")
    task.rider_id = rider.id
    task.status = "accepted"
    task.accepted_at = now()
    for order in task.orders:
        order.rider_id = rider.id
    notify_role("rider", "任务已接", f"{task.task_no} 已接单", "info")
    log_action("骑手接单", task.task_no, f"{task.order_count} 单", actor=rider)
    db.session.commit()
    return task


def rider_pickup(task, rider):
    if task.rider_id != rider.id or task.status != "accepted":
        raise BizError("任务状态异常")
    task.status = "picked"
    task.picked_at = now()
    for order in task.orders:
        if order.status == "ready":
            order.status = "delivering"
            order.picked_at = now()
            notify(order.user_id, "骑手已取餐", f"预计 {order.eta_minutes} 分钟内送达", "info")
    log_action("批量取餐", task.task_no, f"{task.order_count} 单", actor=rider)
    db.session.commit()


def rider_sign(order, rider, code=None, photo=None):
    if order.task and order.task.rider_id != rider.id:
        raise BizError("这不是你的配送单")
    if order.status != "delivering":
        raise BizError("订单不在配送中")
    if code:
        if code != order.pickup_code:
            raise BizError("取餐码不正确")
        way = "取餐码"
    elif photo:
        way = "拍照"
    else:
        raise BizError("请提供取餐码或送达照片")
    order.status = "signed"
    order.signed_at = now()
    order.signed_way = way
    order.signed_photo = photo
    notify(order.user_id, "订单已签收", f"{order.order_no} 已送达（{way}），请确认收货", "info")
    log_action("送达签收", order.order_no, way, actor=rider)
    db.session.commit()
    task = order.task
    if task:
        remaining = [o for o in task.orders if o.status != "signed"]
        if not remaining:
            task.status = "delivered"
            task.signed_at = now()
            db.session.commit()
    return order


def transfer_task(task, rider, reason):
    """转单：两次仍未完成则升级运营人工调度。"""
    task.transfer_count = (task.transfer_count or 0) + 1
    task.rider_id = None
    task.status = "open"
    for order in task.orders:
        order.rider_id = None
        order.transfer_count = (order.transfer_count or 0) + 1
    if task.transfer_count >= 2:
        db.session.add(
            AfterSale(
                ticket_no=gen_no("AS", 12),
                order_id=task.orders[0].id if task.orders else None,
                type="dispatch",
                reason=f"转单 {task.transfer_count} 次升级人工调度：{reason}",
                deadline_at=now() + timedelta(hours=2),
            )
        )
        notify_role("admin", "转单升级", f"{task.task_no} 已转单 {task.transfer_count} 次，请人工调度", "danger")
    log_action("转单", task.task_no, reason, actor=rider)
    db.session.commit()
    return task
