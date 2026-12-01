from datetime import datetime, timedelta

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from sqlalchemy import func

from ..models import (
    AFTER_SALE_STATUS,
    AFTER_SALE_STATUS as ASS,
    AfterSale,
    Building,
    DeliveryTask,
    Dish,
    Notification,
    Order,
    Review,
    RiderScope,
    Shop,
    SysConfig,
    User,
    db,
    now,
)
from ..services.dispatch_service import pack_wave
from ..services.order_service import refund
from ..services.review_service import hide_review
from ..utils import (
    DEFAULT_CONFIG,
    BizError,
    current_user,
    decrypt,
    get_config,
    login_required,
    log_action,
    mask_phone,
    notify,
)

bp = Blueprint("admin", __name__)


@bp.route("/")
@login_required("admin")
def dashboard():
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    week_ago = today - timedelta(days=7)
    orders_today = Order.query.filter(Order.created_at >= today).all()
    paid_today = [o for o in orders_today if o.pay_no]
    signed_today = [o for o in orders_today if o.status == "signed"]

    # 履约时长分布
    buckets = {"≤20": 0, "21-25": 0, "26-35": 0, ">35": 0}
    for o in signed_today:
        if not o.signed_at or not o.paid_at:
            continue
        minutes = (o.signed_at - o.paid_at).total_seconds() / 60
        if minutes <= 20:
            buckets["≤20"] += 1
        elif minutes <= 25:
            buckets["21-25"] += 1
        elif minutes <= 35:
            buckets["26-35"] += 1
        else:
            buckets[">35"] += 1

    total_week = Order.query.filter(Order.created_at >= week_ago, Order.pay_no.isnot(None)).all()
    repeat_users = {}
    for o in total_week:
        repeat_users[o.user_id] = repeat_users.get(o.user_id, 0) + 1
    repeat_rate = round(len([v for v in repeat_users.values() if v >= 2]) / max(len(repeat_users), 1) * 100, 1)
    cancel_rate = round(len([o for o in orders_today if o.status == "cancelled"]) / max(len(orders_today), 1) * 100, 1)

    accept_seconds = [(o.accepted_at - o.paid_at).total_seconds() for o in orders_today if o.accepted_at and o.paid_at]
    ready_seconds = [(o.ready_at - o.accepted_at).total_seconds() for o in orders_today if o.ready_at and o.accepted_at]

    rating_avg = db.session.query(func.avg(Review.rating)).filter(Review.hidden.is_(False)).scalar()
    review_count = Review.query.filter(Review.hidden.is_(False)).count()

    stats = {
        "orders": len(paid_today),
        "gmv": round(sum(o.total_amount for o in paid_today), 2),
        "service_fee": round(sum(o.service_fee for o in paid_today), 2),
        "avg_accept": round(sum(accept_seconds) / max(len(accept_seconds), 1) / 60, 1),
        "avg_ready": round(sum(ready_seconds) / max(len(ready_seconds), 1) / 60, 1),
        "cancel_rate": cancel_rate,
        "repeat_rate": repeat_rate,
        "pickup_ratio": round(len([o for o in orders_today if o.delivery_type == "pickup"]) / max(len(orders_today), 1) * 100, 1),
        "rating": round(float(rating_avg), 1) if rating_avg else 0.0,
        "review_count": review_count,
    }
    late_orders = [o for o in Order.query.filter(Order.status.in_(["paid", "accepted", "ready", "delivering"])).all() if o.is_late]
    unaccepted = Order.query.filter_by(status="paid").order_by(Order.paid_at.asc()).all()
    open_tasks = DeliveryTask.query.filter_by(status="open").count()
    pending_tickets = AfterSale.query.filter_by(status="pending").count()
    pending_shops = Shop.query.filter_by(status="pending").count()
    return render_template(
        "admin/dashboard.html",
        stats=stats,
        buckets=buckets,
        late_orders=late_orders[:8],
        unaccepted=unaccepted[:8],
        open_tasks=open_tasks,
        pending_tickets=pending_tickets,
        pending_shops=pending_shops,
        recent=Order.query.order_by(Order.id.desc()).limit(10).all(),
    )


@bp.route("/merchants")
@login_required("admin")
def merchants():
    shops = Shop.query.order_by(Shop.id.desc()).all()
    return render_template("admin/merchants.html", shops=shops)


@bp.route("/merchants/<int:shop_id>/review", methods=["POST"])
@login_required("admin")
def merchant_review(shop_id):
    shop = db.session.get(Shop, shop_id) or abort(404)
    action = request.form.get("action")
    if action == "approve":
        shop.status = "approved"
        notify(shop.owner_id, "入驻审核通过", f"{shop.name} 已开通，可开始接单", "success")
    elif action == "reject":
        shop.status = "rejected"
        notify(shop.owner_id, "入驻审核未通过", request.form.get("reason") or "资质材料不完整", "warn")
    elif action == "suspend":
        shop.status = "suspended"
        notify(shop.owner_id, "档口已暂停", request.form.get("reason") or "运营暂停营业", "danger")
    log_action("商家审核", shop.name, action)
    db.session.commit()
    flash("操作成功", "success")
    return redirect(url_for("admin.merchants"))


@bp.route("/merchants/<int:shop_id>/config", methods=["POST"])
@login_required("admin")
def merchant_config(shop_id):
    shop = db.session.get(Shop, shop_id) or abort(404)
    shop.fee_rate = request.form.get("fee_rate", type=float) or shop.fee_rate
    shop.slot_limit = request.form.get("slot_limit", type=int) or shop.slot_limit
    shop.open_time = request.form.get("open_time") or shop.open_time
    shop.close_time = request.form.get("close_time") or shop.close_time
    log_action("商家配置", shop.name, f"费率 {shop.fee_rate} 上限 {shop.slot_limit}")
    db.session.commit()
    flash("配置已更新", "success")
    return redirect(url_for("admin.merchants"))


@bp.route("/orders")
@login_required("admin")
def orders():
    status = request.args.get("status", "all")
    q = (request.args.get("q") or "").strip()
    query = Order.query
    if status != "all":
        query = query.filter(Order.status.in_(status.split(",")))
    if q:
        query = query.filter(Order.order_no.contains(q))
    items = query.order_by(Order.id.desc()).limit(80).all()
    riders = User.query.filter_by(role="rider").all()
    return render_template("admin/orders.html", orders=items, status=status, q=q, riders=riders)


@bp.route("/orders/<int:order_id>/reassign", methods=["POST"])
@login_required("admin")
def order_reassign(order_id):
    order = db.session.get(Order, order_id) or abort(404)
    rider_id = request.form.get("rider_id", type=int)
    rider = db.session.get(User, rider_id) if rider_id else None
    if not rider or rider.role != "rider":
        raise BizError("请选择骑手")
    if order.task:
        order.task.rider_id = rider.id
        order.task.status = "accepted"
        order.task.accepted_at = now()
        order.task.picked_at = now() if order.status == "delivering" else order.task.picked_at
    order.rider_id = rider.id
    if order.status == "ready":
        order.status = "delivering"
        order.picked_at = now()
    notify(rider.id, "订单改派", f"{order.order_no} 已指派给你，请尽快处理", "warn")
    notify(order.user_id, "骑手已调整", f"{order.order_no} 已改派新骑手配送", "info")
    log_action("强制改派", order.order_no, f"-> {rider.name}")
    db.session.commit()
    flash("改派成功", "success")
    return redirect(url_for("admin.orders"))


@bp.route("/orders/<int:order_id>/refund", methods=["POST"])
@login_required("admin")
def order_refund(order_id):
    order = db.session.get(Order, order_id) or abort(404)
    refund(order, reason=request.form.get("reason") or "运营手动退款")
    notify(order.user_id, "订单已退款", f"{order.order_no} 已由运营退款 {order.total_amount:.2f} 元", "info")
    log_action("手动退款", order.order_no, request.form.get("reason") or "")
    db.session.commit()
    flash("已发起退款", "success")
    return redirect(url_for("admin.orders"))


@bp.route("/dispatch")
@login_required("admin")
def dispatch():
    configs = []
    for key, (value, label, desc) in DEFAULT_CONFIG.items():
        conf = db.session.get(SysConfig, key)
        configs.append({"key": key, "value": get_config(key), "label": label, "description": desc})
    buildings = Building.query.filter_by(enabled=True).all()
    building_stats = []
    for b in buildings:
        building_stats.append(
            {
                "building": b,
                "ready": Order.query.filter_by(building_id=b.id, status="ready").count(),
                "open_tasks": DeliveryTask.query.filter_by(building_id=b.id, status="open").count(),
                "riders": RiderScope.query.filter_by(building_id=b.id).count(),
            }
        )
    return render_template("admin/dispatch.html", configs=configs, building_stats=building_stats)


@bp.route("/dispatch/save", methods=["POST"])
@login_required("admin")
def dispatch_save():
    for key in DEFAULT_CONFIG:
        if key in request.form:
            conf = db.session.get(SysConfig, key) or SysConfig(key=key, label=DEFAULT_CONFIG[key][1], description=DEFAULT_CONFIG[key][2])
            conf.value = request.form.get(key)
            db.session.add(conf)
    log_action("更新调度配置", "sys_config", "、".join(request.form.keys()))
    db.session.commit()
    flash("调度配置已保存", "success")
    return redirect(url_for("admin.dispatch"))


@bp.route("/dispatch/pack", methods=["POST"])
@login_required("admin")
def dispatch_pack():
    building_id = request.form.get("building_id", type=int)
    task = pack_wave(building_id) if building_id else None
    flash(f"已生成波次 {task.task_no}" if task else "没有待打包订单", "success")
    return redirect(url_for("admin.dispatch"))


@bp.route("/after-sale")
@login_required("admin")
def after_sale():
    status = request.args.get("status", "pending")
    query = AfterSale.query
    if status != "all":
        query = query.filter_by(status=status)
    tickets = query.order_by(AfterSale.id.desc()).limit(60).all()
    return render_template("admin/after_sale.html", tickets=tickets, status=status)


@bp.route("/after-sale/<int:ticket_id>/handle", methods=["POST"])
@login_required("admin")
def after_sale_handle(ticket_id):
    ticket = db.session.get(AfterSale, ticket_id) or abort(404)
    action = request.form.get("action")
    ticket.result = request.form.get("result") or "运营处理"
    ticket.duty = request.form.get("duty") or "platform"
    ticket.handler_id = current_user().id
    ticket.handled_at = now()
    if action == "approve":
        ticket.status = "approved"
        if ticket.order and ticket.order.pay_no and ticket.order.status != "refunded":
            refund(ticket.order, reason=f"售后通过：{ticket.result}")
    elif action == "reject":
        ticket.status = "rejected"
    else:
        ticket.status = "closed"
    if ticket.order:
        notify(ticket.order.user_id, "售后处理结果", f"{ticket.ticket_no}：{AFTER_SALE_STATUS.get(ticket.status)} - {ticket.result}", "info")
    log_action("处理工单", ticket.ticket_no, f"{action}: {ticket.result}")
    db.session.commit()
    flash("工单已处理", "success")
    return redirect(url_for("admin.after_sale"))


@bp.route("/certify")
@login_required("admin")
def certify_list():
    users = User.query.filter(User.certify_status.in_(["pending", "approved", "rejected"])).all()
    return render_template("admin/certify.html", users=users)


@bp.route("/certify/<int:user_id>/review", methods=["POST"])
@login_required("admin")
def certify_review(user_id):
    user = db.session.get(User, user_id) or abort(404)
    action = request.form.get("action")
    user.certify_status = "approved" if action == "approve" else "rejected"
    notify(user.id, "认证结果", "学号认证已通过" if action == "approve" else "认证未通过，请重新提交", "success" if action == "approve" else "warn")
    log_action("认证审核", user.name, action)
    db.session.commit()
    flash("已处理", "success")
    return redirect(url_for("admin.certify_list"))


@bp.route("/reviews")
@login_required("admin")
def reviews():
    rating = request.args.get("rating", "all")
    query = Review.query
    if rating in {"1", "2", "3"}:
        query = query.filter(Review.rating.in_([int(rating), int(rating) + 1]))
    elif rating == "hidden":
        query = query.filter(Review.hidden.is_(True))
    items = query.order_by(Review.id.desc()).limit(80).all()
    avg = db.session.query(func.avg(Review.rating)).filter(Review.hidden.is_(False)).scalar()
    total = Review.query.filter(Review.hidden.is_(False)).count()
    low = Review.query.filter(Review.hidden.is_(False), Review.rating <= 2).count()
    return render_template("admin/reviews.html", reviews=items, status=rating, rating=round(float(avg), 1) if avg else 0, total=total, low=low)


@bp.route("/reviews/<int:review_id>/toggle", methods=["POST"])
@login_required("admin")
def review_toggle(review_id):
    review = db.session.get(Review, review_id) or abort(404)
    hide_review(review, not review.hidden)
    flash("已隐藏该评价" if review.hidden else "已恢复该评价", "success")
    return redirect(request.referrer or url_for("admin.reviews"))


@bp.route("/notifications")
@login_required("admin")
def notifications():
    items = Notification.query.filter((Notification.role == "admin") | (Notification.user_id == current_user().id)).order_by(Notification.id.desc()).limit(60).all()
    for n in items:
        n.read = True
    db.session.commit()
    return render_template("notifications.html", items=items)
