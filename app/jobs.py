"""定时任务：接单超时提醒/自动取消、无人接单加价、超时通知、波次补发。

对应 PRD「核心业务流程与异常分支」四条时间规则，全部幂等执行。
"""
import logging
from datetime import datetime, timedelta

from apscheduler.schedulers.background import BackgroundScheduler

from .models import DeliveryTask, Order, db, now
from .services.dispatch_service import pack_wave
from .services.order_service import release_stock, refund
from .utils import get_config_int, notify, notify_role

logger = logging.getLogger("campus-food.jobs")
_scheduler = None


def job_accept_timeout(app):
    """商家 3 分钟未接单提醒，5 分钟自动取消并退款。"""
    with app.app_context():
        warn_min = 3
        cancel_min = get_config_int("auto_cancel_minutes") or 5
        orders = Order.query.filter(Order.status == "paid").all()
        changed = False
        for order in orders:
            waited = order.minutes_since_paid
            if waited >= cancel_min:
                release_stock(order)
                order.status = "cancelled"
                order.cancel_reason = "商家超时未接单，系统自动取消"
                order.cancel_by = "system"
                order.cancelled_at = now()
                if order.pay_no:
                    refund(order, reason="商家超时未接单自动退款")
                notify(
                    order.user_id,
                    "订单已自动取消",
                    f"商家超过 {cancel_min} 分钟未接单，{order.order_no} 已取消并退款。可看看同楼其他档口",
                    "warn",
                )
                notify(order.shop.owner_id, "订单超时取消", f"{order.order_no} 未及时接单已自动取消", "danger")
                changed = True
            elif waited >= warn_min and not order.reminded:
                order.reminded = True
                notify(order.shop.owner_id, "接单提醒", f"{order.order_no} 已等待 {waited} 分钟，请尽快接单", "warn")
                changed = True
        if changed:
            db.session.commit()


def job_no_rider(app):
    """无人接单：进入公共池并临时上调配送费，超时 10 分钟通知用户改约自提。"""
    with app.app_context():
        warn_min = 8
        changed = False
        for task in DeliveryTask.query.filter_by(status="open").all():
            waited = int((now() - task.created_at).total_seconds() // 60)
            if waited >= warn_min and not getattr(task, "surged", False):
                task.income = round(task.income * 1.3, 2)
                task.surged = True
                notify_role("rider", "加价任务", f"{task.task_no} 已加价至 {task.income:.2f} 元，先到先得", "warn")
                changed = True
        late_min = 10
        for order in Order.query.filter(Order.status.in_(["paid", "accepted", "ready", "delivering"])).all():
            if order.expect_at and now() > order.expect_at + timedelta(minutes=late_min) and not order.late_notified:
                order.late_notified = True
                notify(
                    order.user_id,
                    "配送超时提醒",
                    f"{order.order_no} 已超过预计送达时间，可改约楼栋自提点取餐，或联系客服处理",
                    "danger",
                )
                changed = True
        if changed:
            db.session.commit()


def job_pack_wave(app):
    """按波次间隔补发配送单，覆盖出餐但尚未打包的订单。"""
    with app.app_context():
        from .models import Building

        for building in Building.query.filter_by(enabled=True).all():
            if Order.query.filter_by(building_id=building.id, status="ready", task_id=None).count():
                pack_wave(building.id)


def init_scheduler(app):
    global _scheduler
    if _scheduler:
        return _scheduler
    _scheduler = BackgroundScheduler(timezone="Asia/Shanghai")
    _scheduler.add_job(job_accept_timeout, "interval", seconds=30, args=[app], id="accept_timeout", replace_existing=True)
    _scheduler.add_job(job_no_rider, "interval", seconds=60, args=[app], id="no_rider", replace_existing=True)
    _scheduler.add_job(job_pack_wave, "interval", seconds=90, args=[app], id="pack_wave", replace_existing=True)
    _scheduler.start()
    logger.info("scheduler started at %s", datetime.now())
    return _scheduler
