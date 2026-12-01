from datetime import datetime
from io import StringIO

from flask import Blueprint, Response, abort, flash, redirect, render_template, request, url_for

from ..models import Dish, Order, Review, Shop, db, now
from ..services.dispatch_service import mark_ready, merchant_accept, merchant_reject, slot_delay_now
from ..services.review_service import reply_review, shop_rating, star_distribution
from ..utils import BizError, current_user, login_required, log_action

bp = Blueprint("merchant", __name__)


def my_shop():
    user = current_user()
    shop = Shop.query.filter_by(owner_id=user.id).first()
    if not shop:
        raise BizError("当前账号未绑定档口，请联系运营")
    return shop


@bp.route("/")
@login_required("merchant")
def dashboard():
    shop = my_shop()
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    orders_today = Order.query.filter(Order.shop_id == shop.id, Order.created_at >= today).all()
    paid_today = [o for o in orders_today if o.pay_no]
    pending = Order.query.filter_by(shop_id=shop.id, status="paid").order_by(Order.paid_at.asc()).all()
    accepted = Order.query.filter_by(shop_id=shop.id, status="accepted").count()
    ready = Order.query.filter_by(shop_id=shop.id, status="ready").count()
    sold_out = shop.dishes.filter(Dish.stock <= 0).count()
    stats = {
        "orders": len(paid_today),
        "amount": round(sum(o.total_amount for o in paid_today), 2),
        "service_fee": round(sum(o.service_fee for o in paid_today), 2),
        "pending": len(pending),
        "accepted": accepted,
        "ready": ready,
        "sold_out": sold_out,
    }
    avg_accept = [o for o in orders_today if o.accepted_at and o.paid_at]
    stats["accept_seconds"] = round(
        sum((o.accepted_at - o.paid_at).total_seconds() for o in avg_accept) / max(len(avg_accept), 1), 0
    )
    rating, rating_count = shop_rating(shop.id)
    stats["rating"] = rating
    stats["rating_count"] = rating_count
    stats["unreplied"] = Review.query.filter_by(shop_id=shop.id, reply=None, hidden=False).count()
    return render_template("merchant/dashboard.html", shop=shop, stats=stats, pending=pending, slot_delay=slot_delay_now(shop))


@bp.route("/orders")
@login_required("merchant")
def orders():
    shop = my_shop()
    status = request.args.get("status", "paid")
    query = Order.query.filter_by(shop_id=shop.id)
    if status != "all":
        query = query.filter(Order.status.in_(status.split(",")))
    items = query.order_by(Order.id.desc()).limit(60).all()
    counts = {s: Order.query.filter_by(shop_id=shop.id, status=s).count() for s in ["paid", "accepted", "ready", "delivering", "signed"]}
    return render_template("merchant/orders.html", shop=shop, orders=items, status=status, counts=counts)


@bp.route("/order/<int:order_id>/accept", methods=["POST"])
@login_required("merchant")
def accept(order_id):
    shop = my_shop()
    order = db.session.get(Order, order_id)
    if not order or order.shop_id != shop.id:
        abort(404)
    merchant_accept(order, current_user())
    flash("已接单", "success")
    return redirect(request.referrer or url_for("merchant.orders"))


@bp.route("/order/<int:order_id>/reject", methods=["POST"])
@login_required("merchant")
def reject(order_id):
    shop = my_shop()
    order = db.session.get(Order, order_id)
    if not order or order.shop_id != shop.id:
        abort(404)
    reason = request.form.get("reason") or "产能不足"
    merchant_reject(order, current_user(), reason)
    flash("已拒单并自动退款", "success")
    return redirect(request.referrer or url_for("merchant.orders"))


@bp.route("/order/<int:order_id>/ready", methods=["POST"])
@login_required("merchant")
def ready(order_id):
    shop = my_shop()
    order = db.session.get(Order, order_id)
    if not order or order.shop_id != shop.id:
        abort(404)
    mark_ready(order, current_user())
    flash("已标记出餐，系统已按楼栋打包波次", "success")
    return redirect(request.referrer or url_for("merchant.orders"))


@bp.route("/dishes")
@login_required("merchant")
def dishes():
    shop = my_shop()
    items = shop.dishes.order_by(Dish.sort_weight.desc(), Dish.id.asc()).all()
    return render_template("merchant/dishes.html", shop=shop, dishes=items)


@bp.route("/dishes/save", methods=["POST"])
@login_required("merchant")
def dish_save():
    shop = my_shop()
    dish_id = request.form.get("dish_id", type=int)
    name = (request.form.get("name") or "").strip()
    price = request.form.get("price", type=float) or 0
    stock = request.form.get("stock", type=int) or 0
    limit = request.form.get("limit_per_order", type=int) or 5
    spec = (request.form.get("spec") or "标准份").strip()
    emoji = (request.form.get("emoji") or "🍱").strip()
    if not name or price <= 0:
        raise BizError("菜名与价格必填")
    if dish_id:
        dish = db.session.get(Dish, dish_id)
        if not dish or dish.shop_id != shop.id:
            abort(404)
    else:
        dish = Dish(shop_id=shop.id)
        db.session.add(dish)
    dish.name = name
    dish.price = price
    dish.stock = stock
    dish.limit_per_order = limit
    dish.spec = spec
    dish.emoji = emoji
    dish.status = request.form.get("status") or "on"
    log_action("菜品保存", name, f"{price} 元 / 库存 {stock}", actor=current_user())
    db.session.commit()
    flash("菜品已保存", "success")
    return redirect(url_for("merchant.dishes"))


@bp.route("/dishes/<int:dish_id>/toggle", methods=["POST"])
@login_required("merchant")
def dish_toggle(dish_id):
    shop = my_shop()
    dish = db.session.get(Dish, dish_id)
    if not dish or dish.shop_id != shop.id:
        abort(404)
    dish.status = "off" if dish.status == "on" else "on"
    db.session.commit()
    flash(f"{dish.name} 已{'下架' if dish.status == 'off' else '上架'}", "success")
    return redirect(url_for("merchant.dishes"))


@bp.route("/shop/toggle", methods=["POST"])
@login_required("merchant")
def shop_toggle():
    shop = my_shop()
    shop.status = "suspended" if shop.status == "approved" else "approved"
    db.session.commit()
    flash("已切换营业状态", "success")
    return redirect(url_for("merchant.dashboard"))


@bp.route("/reviews")
@login_required("merchant")
def reviews():
    shop = my_shop()
    filter_by = request.args.get("filter", "all")
    query = Review.query.filter_by(shop_id=shop.id)
    if filter_by == "low":
        query = query.filter(Review.rating <= 3)
    elif filter_by == "unreplied":
        query = query.filter(Review.reply.is_(None))
    items = query.order_by(Review.id.desc()).limit(80).all()
    rating, count = shop_rating(shop.id)
    return render_template(
        "merchant/reviews.html",
        shop=shop,
        reviews=items,
        filter_by=filter_by,
        rating=rating,
        count=count,
        dist=star_distribution(shop.id),
        low=Review.query.filter(Review.shop_id == shop.id, Review.rating <= 3, Review.hidden.is_(False)).count(),
        unreplied=Review.query.filter(Review.shop_id == shop.id, Review.reply.is_(None)).count(),
    )


@bp.route("/reviews/<int:review_id>/reply", methods=["POST"])
@login_required("merchant")
def review_reply(review_id):
    shop = my_shop()
    review = db.session.get(Review, review_id)
    if not review or review.shop_id != shop.id:
        abort(404)
    reply_review(review, request.form.get("reply"), actor=current_user())
    flash("回复已发布", "success")
    return redirect(url_for("merchant.reviews"))


@bp.route("/settle")
@login_required("merchant")
def settle():
    shop = my_shop()
    day = request.args.get("date") or datetime.now().strftime("%Y-%m-%d")
    start = datetime.strptime(day, "%Y-%m-%d")
    end = start.replace(hour=23, minute=59, second=59)
    rows = (
        Order.query.filter(Order.shop_id == shop.id, Order.created_at >= start, Order.created_at <= end)
        .order_by(Order.id.desc())
        .all()
    )
    paid_rows = [o for o in rows if o.pay_no and o.status not in ("refunded", "cancelled")]
    summary = {
        "count": len(paid_rows),
        "goods": round(sum(o.goods_amount for o in paid_rows), 2),
        "service_fee": round(sum(o.service_fee for o in paid_rows), 2),
        "settle": round(sum(o.goods_amount - o.service_fee for o in paid_rows), 2),
        "refund": round(sum(o.total_amount for o in rows if o.status == "refunded"), 2),
    }
    return render_template("merchant/settle.html", shop=shop, rows=rows, summary=summary, day=day)


@bp.route("/settle/export")
@login_required("merchant")
def settle_export():
    shop = my_shop()
    day = request.args.get("date") or datetime.now().strftime("%Y-%m-%d")
    start = datetime.strptime(day, "%Y-%m-%d")
    end = start.replace(hour=23, minute=59, second=59)
    rows = Order.query.filter(Order.shop_id == shop.id, Order.created_at >= start, Order.created_at <= end).all()
    buf = StringIO()
    buf.write("订单号,下单时间,状态,商品金额,服务费,应付用户,结算金额,楼栋\n")
    for o in rows:
        building = o.building.name if o.building else ""
        buf.write(
            f"{o.order_no},{o.created_at:%Y-%m-%d %H:%M},{o.status_text},{o.goods_amount:.2f},{o.service_fee:.2f},"
            f"{o.total_amount:.2f},{o.goods_amount - o.service_fee:.2f},{building}\n"
        )
    data = "\ufeff" + buf.getvalue()
    return Response(
        data,
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename=settle-{day}.csv"},
    )
