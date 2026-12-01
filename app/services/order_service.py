"""交易主链路：下单、支付（幂等）、状态流转、取消与退款。"""
from datetime import datetime, timedelta

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from ..models import (
    ORDER_FLOW,
    AfterSale,
    Building,
    Dish,
    Order,
    OrderItem,
    PaymentLog,
    PickupPoint,
    Shop,
    ShopBuilding,
    db,
    now,
)
from ..utils import BizError, gen_no, gen_pickup_code, get_config_float, log_action, notify


# ---------------------------------------------------------------- 状态机
def transition(order, to_status, **fields):
    """唯一的状态变更入口：所有流转必须经过这里，禁止跨表直接改状态。"""
    allowed = ORDER_FLOW.get(order.status, set())
    if to_status not in allowed:
        raise BizError(f"订单状态不允许从「{order.status}」变更为「{to_status}」")
    order.status = to_status
    stamp_map = {
        "paid": "paid_at",
        "accepted": "accepted_at",
        "ready": "ready_at",
        "delivering": "picked_at",
        "signed": "signed_at",
        "cancelled": "cancelled_at",
    }
    if to_status in stamp_map:
        setattr(order, stamp_map[to_status], now())
        if to_status == "cancelled":
            order.cancelled_at = now()
    for k, v in fields.items():
        setattr(order, k, v)
    return order


# ---------------------------------------------------------------- 计价
def quote(user, shop, building_id, delivery_type, items):
    """服务端重算价格，前端传价格一律不信任。"""
    if shop.status != "approved":
        raise BizError("该档口暂未营业")
    scope = ShopBuilding.query.filter_by(shop_id=shop.id, building_id=building_id).first()
    if not scope:
        raise BizError("该档口不配送到当前楼栋")

    goods_amount = 0.0
    lines = []
    for dish_id, qty in items:
        if qty <= 0:
            continue
        dish = db.session.get(Dish, dish_id)
        if not dish or dish.shop_id != shop.id:
            raise BizError("菜品不存在")
        if dish.sold_out:
            raise BizError(f"「{dish.name}」已售罄")
        if qty > dish.limit_per_order:
            raise BizError(f"「{dish.name}」单笔限购 {dish.limit_per_order} 份")
        if dish.stock < qty:
            raise BizError(f"「{dish.name}」库存不足，仅剩 {dish.stock} 份")
        goods_amount += dish.price * qty
        lines.append((dish, qty))

    if not lines:
        raise BizError("购物车为空")
    if goods_amount < scope.min_price:
        raise BizError(f"该楼栋起送价 {scope.min_price:.0f} 元，还差 {scope.min_price - goods_amount:.2f} 元")

    surge = get_config_float("peak_surge") if is_peak() else 1.0
    if get_config_float("bad_weather") >= 1:
        surge *= get_config_float("weather_rate")
    delivery_fee = 0.0 if delivery_type == "pickup" else round(scope.delivery_fee * surge, 2)
    service_fee = round(goods_amount * shop.fee_rate, 2)
    total = round(goods_amount + delivery_fee, 2)
    eta = scope.eta_minutes + slot_delay(shop)
    if get_config_float("bad_weather") >= 1:
        eta += 10

    return {
        "lines": lines,
        "scope": scope,
        "goods_amount": round(goods_amount, 2),
        "delivery_fee": delivery_fee,
        "service_fee": service_fee,
        "discount_amount": 0.0,
        "total_amount": total,
        "eta_minutes": eta,
    }


def is_peak():
    hm = datetime.now().strftime("%H:%M")
    return "11:40" <= hm <= "12:20" or "17:40" <= hm <= "18:20"


def slot_delay(shop):
    """每 10 分钟接单量超过上限时，顺延预计送达时间而不是拒单。"""
    window_start = datetime.now().replace(second=0, microsecond=0)
    window_start = window_start - timedelta(minutes=window_start.minute % 10)
    count = Order.query.filter(
        Order.shop_id == shop.id, Order.accepted_at >= window_start, Order.status.in_(["accepted", "ready", "delivering", "signed"])
    ).count()
    if shop.slot_limit and count >= shop.slot_limit:
        overflow = count - shop.slot_limit + 1
        return 10 * overflow
    return 0


# ---------------------------------------------------------------- 下单
def create_order(user, shop_id, building_id, floor, room, delivery_type, remark, items):
    if user.certify_status != "approved":
        raise BizError("请先完成学号认证后再下单")
    shop = db.session.get(Shop, shop_id)
    if not shop:
        raise BizError("档口不存在")
    building = db.session.get(Building, building_id)
    if not building or not building.enabled:
        raise BizError("楼栋不存在，请从列表中选择")
    floor = int(floor or 0)
    if floor < 1 or floor > building.floors:
        raise BizError(f"{building.name} 共 {building.floors} 层，楼层不正确")
    if delivery_type not in ("room", "pickup"):
        raise BizError("配送方式不正确")
    if delivery_type == "room" and not str(room or "").strip():
        raise BizError("请填写房间号")

    data = quote(user, shop, building_id, delivery_type, items)

    # 条件更新扣减库存，避免超卖
    for dish, qty in data["lines"]:
        res = db.session.execute(
            update(Dish)
            .where(Dish.id == dish.id, Dish.stock >= qty, Dish.status == "on")
            .values(stock=Dish.stock - qty, sold=Dish.sold + qty)
        )
        if res.rowcount == 0:
            db.session.rollback()
            raise BizError(f"「{dish.name}」刚被抢完，请调整后再下单")

    point = None
    if delivery_type == "pickup":
        point = PickupPoint.query.filter_by(building_id=building_id, enabled=True).first()

    order = Order(
        order_no=gen_no("SO"),
        user_id=user.id,
        shop_id=shop.id,
        status="pending_pay",
        building_id=building_id,
        pickup_point_id=point.id if point else None,
        floor=floor if delivery_type == "room" else None,
        room=room if delivery_type == "room" else None,
        delivery_type=delivery_type,
        goods_amount=data["goods_amount"],
        delivery_fee=data["delivery_fee"],
        service_fee=data["service_fee"],
        discount_amount=data["discount_amount"],
        total_amount=data["total_amount"],
        remark=remark,
        eta_minutes=data["eta_minutes"],
        pickup_code=gen_pickup_code(),
    )
    db.session.add(order)
    db.session.flush()
    for dish, qty in data["lines"]:
        db.session.add(
            OrderItem(order_id=order.id, dish_id=dish.id, name=dish.name, spec=dish.spec, price=dish.price, qty=qty)
        )
    log_action("创建订单", order.order_no, f"金额 {order.total_amount} 元")
    db.session.commit()
    return order


# ---------------------------------------------------------------- 支付
def pay_order(order, pay_no=None, channel="mock"):
    """模拟聚合支付回调。pay_no 唯一索引保证重复回调幂等。"""
    if order.status not in ("pending_pay",):
        if order.pay_no and order.status in ("paid", "accepted", "ready", "delivering", "signed"):
            return order, True
        raise BizError("当前订单状态不可支付")

    pay_no = pay_no or f"MOCK{order.order_no}"
    try:
        db.session.add(PaymentLog(pay_no=pay_no, order_no=order.order_no, amount=order.total_amount, source=channel))
        db.session.flush()
    except IntegrityError:
        db.session.rollback()
        order = Order.query.filter_by(order_no=order.order_no).first()
        return order, True  # 重复回调，按幂等处理

    transition(
        order,
        "paid",
        pay_no=pay_no,
        pay_channel=channel,
        expect_at=now() + timedelta(minutes=order.eta_minutes),
    )
    shop = order.shop
    notify(order.user_id, "支付成功", f"订单 {order.order_no} 已支付，等待 {shop.name} 接单", "info")
    notify(shop.owner_id, "新订单", f"{order.order_no} 待接单，请在 5 分钟内处理", "warn")
    log_action("支付成功", order.order_no, f"{order.total_amount} 元 / {pay_no}")
    db.session.commit()
    return order, False


# ---------------------------------------------------------------- 取消与退款
def cancel_order(order, by, reason):
    if by == "user":
        if order.status == "pending_pay":
            release_stock(order)
            transition(order, "cancelled", cancel_reason=reason or "用户取消", cancel_by="user")
        elif order.status == "paid":
            release_stock(order)
            transition(order, "cancelled", cancel_reason=reason or "用户取消（商家未接单）", cancel_by="user")
            refund(order, reason="商家接单前用户取消")
        elif order.status == "accepted":
            raise BizError("商家已接单，取消需商家同意，请提交售后申请")
        else:
            raise BizError("当前状态不可取消")
    else:
        if order.status not in ("paid", "accepted"):
            raise BizError("当前状态不可取消")
        release_stock(order)
        transition(order, "cancelled", cancel_reason=reason or "商家取消", cancel_by=by)
        if order.pay_no:
            refund(order, reason="商家取消订单")
    notify(order.user_id, "订单已取消", f"{order.order_no}：{order.cancel_reason}", "warn")
    log_action("取消订单", order.order_no, f"by={by} reason={reason}")
    db.session.commit()
    return order


def refund(order, reason="退款"):
    if order.status in ("refunded", "cancelled") and order.pay_no is None:
        return
    order.status = "refunded"
    order.cancel_reason = reason
    order.cancelled_at = order.cancelled_at or now()
    notify(order.user_id, "退款已发起", f"{order.order_no} 退款 {order.total_amount:.2f} 元，1—3 个工作日到账", "info")
    log_action("发起退款", order.order_no, reason)
    db.session.flush()


def release_stock(order):
    for item in order.items:
        if item.dish_id:
            db.session.execute(
                update(Dish).where(Dish.id == item.dish_id).values(stock=Dish.stock + item.qty, sold=Dish.sold - item.qty)
            )


def create_after_sale(order, kind, reason, evidence=None):
    ticket = AfterSale(
        ticket_no=gen_no("AS", 12),
        order_id=order.id,
        type=kind,
        reason=reason,
        user_evidence=evidence,
        deadline_at=now() + timedelta(hours=2),
    )
    db.session.add(ticket)
    log_action("提交售后", ticket.ticket_no, f"{kind}: {reason}")
    db.session.commit()
    return ticket
