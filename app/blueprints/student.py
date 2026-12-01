from datetime import datetime

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, session, url_for

from ..models import (
    CERTIFY_STATUS,
    REVIEW_TAGS,
    Building,
    Dish,
    Notification,
    Order,
    PickupPoint,
    Shop,
    ShopBuilding,
    db,
    now,
)
from ..services.order_service import cancel_order, create_after_sale, create_order, pay_order, quote, release_stock
from ..services.review_service import (
    create_review,
    rating_map,
    recent_reviews,
    review_of_order,
    shop_rating,
)
from ..utils import BizError, current_user, decrypt, login_required, mask_student_no, notify

bp = Blueprint("student", __name__)


# ---------------------------------------------------------------- 工具
def shop_open(shop):
    hm = datetime.now().strftime("%H:%M")
    return shop.open_time <= hm <= shop.close_time


def current_building():
    user = current_user()
    bid = request.args.get("building_id", type=int)
    if bid:
        return db.session.get(Building, bid)
    if user and user.default_building_id:
        return user.default_building
    return Building.query.filter_by(enabled=True).first()


def cart_data():
    cart = session.get("cart") or {"shop_id": None, "items": {}}
    return cart


def save_cart(cart):
    session["cart"] = cart
    session.modified = True


def cart_detail(cart):
    if not cart.get("shop_id"):
        return None, [], 0
    shop = db.session.get(Shop, cart["shop_id"])
    items = []
    total = 0
    for dish_id, qty in list(cart["items"].items()):
        dish = db.session.get(Dish, int(dish_id))
        if not dish:
            continue
        items.append({"dish": dish, "qty": qty, "subtotal": round(dish.price * qty, 2)})
        total += dish.price * qty
    return shop, items, round(total, 2)


# ---------------------------------------------------------------- 首页
@bp.route("/student/")
@login_required("student")
def index():
    user = current_user()
    building = current_building()
    keyword = (request.args.get("q") or "").strip()
    category = request.args.get("category") or "全部"

    shops = Shop.query.filter_by(status="approved").order_by(Shop.sort_weight.desc(), Shop.id.asc()).all()
    cards = []
    for shop in shops:
        scope = ShopBuilding.query.filter_by(shop_id=shop.id, building_id=building.id).first() if building else None
        if not scope:
            continue
        if keyword and keyword not in shop.name and not any(keyword in d.name for d in shop.dishes):
            continue
        if category != "全部" and shop.category != category:
            continue
        dishes = shop.dishes.filter_by(status="on").order_by(Dish.sort_weight.desc()).limit(3).all()
        cards.append({"shop": shop, "scope": scope, "dishes": dishes, "open": shop_open(shop)})

    buildings = Building.query.filter_by(enabled=True).all()
    ratings = rating_map([card["shop"].id for card in cards])
    return render_template(
        "student/index.html",
        cards=cards,
        building=building,
        buildings=buildings,
        keyword=keyword,
        category=category,
        categories=["全部", "食堂档口", "校门口小店", "夜宵"],
        ratings=ratings,
        cart_count=sum((cart_data().get("items") or {}).values()),
    )


@bp.route("/student/building", methods=["POST"])
@login_required("student")
def switch_building():
    user = current_user()
    bid = request.form.get("building_id", type=int)
    if bid:
        user.default_building_id = bid
        db.session.commit()
    return redirect(request.referrer or url_for("student.index"))


# ---------------------------------------------------------------- 店铺
@bp.route("/student/shop/<int:shop_id>")
@login_required("student")
def shop_detail(shop_id):
    shop = db.session.get(Shop, shop_id) or abort(404)
    building = current_building()
    scope = ShopBuilding.query.filter_by(shop_id=shop.id, building_id=building.id).first() if building else None
    if not scope:
        raise BizError("该档口不配送到当前楼栋，请切换楼栋")
    dishes = shop.dishes.filter_by(status="on").order_by(Dish.sort_weight.desc(), Dish.id.asc()).all()
    cart = cart_data()
    my_items = cart["items"] if cart.get("shop_id") == shop.id else {}
    avg, count = shop_rating(shop.id)
    return render_template(
        "student/shop.html",
        shop=shop,
        scope=scope,
        dishes=dishes,
        building=building,
        my_items=my_items,
        open=shop_open(shop),
        rating=avg,
        rating_count=count,
        reviews=recent_reviews(shop.id, limit=3),
    )


# ---------------------------------------------------------------- 购物车
@bp.route("/student/cart/add", methods=["POST"])
@login_required("student")
def cart_add():
    dish_id = request.form.get("dish_id", type=int)
    qty = request.form.get("qty", type=int) or 1
    dish = db.session.get(Dish, dish_id) or abort(404)
    if dish.sold_out:
        raise BizError(f"「{dish.name}」已售罄")
    cart = cart_data()
    if cart.get("shop_id") and cart["shop_id"] != dish.shop_id:
        cart = {"shop_id": dish.shop_id, "items": {}}
    cart["shop_id"] = dish.shop_id
    items = cart.setdefault("items", {})
    new_qty = items.get(str(dish_id), 0) + qty
    if new_qty > dish.limit_per_order:
        raise BizError(f"「{dish.name}」单笔限购 {dish.limit_per_order} 份")
    if new_qty > dish.stock:
        raise BizError(f"「{dish.name}」库存不足，仅剩 {dish.stock} 份")
    items[str(dish_id)] = new_qty
    save_cart(cart)
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify({"code": 0, "count": sum(items.values())})
    return redirect(request.referrer or url_for("student.shop_detail", shop_id=dish.shop_id))


@bp.route("/student/cart/set", methods=["POST"])
@login_required("student")
def cart_set():
    dish_id = request.form.get("dish_id", type=int)
    qty = request.form.get("qty", type=int) or 0
    cart = cart_data()
    if cart.get("shop_id"):
        if qty <= 0:
            cart["items"].pop(str(dish_id), None)
        else:
            cart["items"][str(dish_id)] = qty
        save_cart(cart)
    return redirect(request.referrer or url_for("student.cart"))


@bp.route("/student/cart")
@login_required("student")
def cart():
    cart = cart_data()
    shop, items, total = cart_detail(cart)
    building = current_building()
    scope = ShopBuilding.query.filter_by(shop_id=shop.id, building_id=building.id).first() if shop and building else None
    points = PickupPoint.query.filter_by(building_id=building.id, enabled=True).all() if building else []
    return render_template(
        "student/cart.html", shop=shop, items=items, total=total, scope=scope, building=building, points=points
    )


# ---------------------------------------------------------------- 结算与下单
@bp.route("/student/checkout")
@login_required("student")
def checkout():
    cart = cart_data()
    shop, items, total = cart_detail(cart)
    if not shop or not items:
        raise BizError("购物车是空的")
    building = current_building()
    delivery_type = request.args.get("type", "room")
    payload = [(int(d), q) for d, q in cart["items"].items()]
    quote_data = quote(current_user(), shop, building.id, delivery_type, payload)
    points = PickupPoint.query.filter_by(building_id=building.id, enabled=True).all()
    return render_template(
        "student/checkout.html",
        shop=shop,
        items=items,
        quote=quote_data,
        building=building,
        delivery_type=delivery_type,
        points=points,
        user=current_user(),
    )


@bp.route("/student/orders/create", methods=["POST"])
@login_required("student")
def orders_create():
    cart = cart_data()
    if not cart.get("shop_id"):
        raise BizError("购物车是空的")
    building_id = request.form.get("building_id", type=int)
    payload = [(int(d), q) for d, q in cart["items"].items()]
    order = create_order(
        current_user(),
        cart["shop_id"],
        building_id,
        request.form.get("floor"),
        request.form.get("room"),
        request.form.get("delivery_type", "room"),
        request.form.get("remark", ""),
        payload,
    )
    session["cart"] = {"shop_id": None, "items": {}}
    return redirect(url_for("student.pay_page", order_no=order.order_no))


@bp.route("/student/order/<order_no>/pay")
@login_required("student")
def pay_page(order_no):
    order = Order.query.filter_by(order_no=order_no, user_id=current_user().id).first_or_404()
    return render_template("student/pay.html", order=order)


@bp.route("/student/order/<order_no>/pay", methods=["POST"])
@login_required("student")
def do_pay(order_no):
    order = Order.query.filter_by(order_no=order_no, user_id=current_user().id).first_or_404()
    pay_order(order)
    return redirect(url_for("student.order_detail", order_no=order_no, paid=1))


# ---------------------------------------------------------------- 订单
@bp.route("/student/orders")
@login_required("student")
def orders():
    status = request.args.get("status", "all")
    query = Order.query.filter_by(user_id=current_user().id)
    if status == "unreviewed":
        orders = [o for o in query.filter(Order.status == "signed").order_by(Order.id.desc()).all() if not o.review]
    elif status != "all":
        orders = query.filter(Order.status.in_(status.split(","))).order_by(Order.id.desc()).all()
    else:
        orders = query.order_by(Order.id.desc()).all()
    return render_template("student/orders.html", orders=orders, status=status)


@bp.route("/student/order/<order_no>")
@login_required("student")
def order_detail(order_no):
    order = Order.query.filter_by(order_no=order_no, user_id=current_user().id).first_or_404()
    return render_template(
        "student/order_detail.html",
        order=order,
        review=order.review,
        can_review=order.status == "signed" and order.review is None,
    )


@bp.route("/student/order/<order_no>/review", methods=["GET", "POST"])
@login_required("student")
def review_page(order_no):
    order = Order.query.filter_by(order_no=order_no, user_id=current_user().id).first_or_404()
    if request.method == "POST":
        create_review(
            current_user(),
            order,
            request.form.get("rating"),
            tags=request.form.getlist("tags"),
            content=request.form.get("content"),
            images=request.form.get("images"),
        )
        flash("评价已提交，感谢你的反馈", "success")
        return redirect(url_for("student.order_detail", order_no=order_no))
    if order.status != "signed":
        raise BizError("订单签收后才能评价")
    return render_template("student/review.html", order=order, review=review_of_order(order), tags=REVIEW_TAGS)


@bp.route("/student/order/<order_no>/cancel", methods=["POST"])
@login_required("student")
def order_cancel(order_no):
    order = Order.query.filter_by(order_no=order_no, user_id=current_user().id).first_or_404()
    cancel_order(order, "user", request.form.get("reason", "用户主动取消"))
    flash("订单已取消" + ("，支付金额将原路退回" if order.pay_no else ""), "success")
    return redirect(url_for("student.order_detail", order_no=order_no))


@bp.route("/student/order/<order_no>/confirm", methods=["POST"])
@login_required("student")
def order_confirm(order_no):
    order = Order.query.filter_by(order_no=order_no, user_id=current_user().id).first_or_404()
    if order.status != "delivering":
        raise BizError("订单不在配送中")
    order.status = "signed"
    order.signed_at = now()
    order.signed_way = "用户确认"
    db.session.commit()
    flash("已确认收货", "success")
    return redirect(url_for("student.order_detail", order_no=order_no))


@bp.route("/student/order/<order_no>/after-sale", methods=["POST"])
@login_required("student")
def order_after_sale(order_no):
    order = Order.query.filter_by(order_no=order_no, user_id=current_user().id).first_or_404()
    create_after_sale(order, request.form.get("type", "refund"), request.form.get("reason", "未填写原因"), request.form.get("evidence"))
    flash("售后申请已提交，运营将在 2 小时内处理", "success")
    return redirect(url_for("student.order_detail", order_no=order_no))


# ---------------------------------------------------------------- 地址簿
@bp.route("/student/addresses")
@login_required("student")
def addresses():
    user = current_user()
    buildings = Building.query.filter_by(enabled=True).all()
    points = PickupPoint.query.filter_by(enabled=True).all()
    return render_template("student/addresses.html", buildings=buildings, points=points, user=user)


@bp.route("/student/addresses/save", methods=["POST"])
@login_required("student")
def address_save():
    user = current_user()
    bid = request.form.get("building_id", type=int)
    building = db.session.get(Building, bid)
    if not building:
        raise BizError("请从列表中选择楼栋")
    floor = request.form.get("floor", type=int)
    if not floor or floor < 1 or floor > building.floors:
        raise BizError(f"{building.name} 共 {building.floors} 层，楼层不正确")
    user.default_building_id = building.id
    user.default_floor = floor
    user.default_room = (request.form.get("room") or "").strip() or user.default_room
    db.session.commit()
    flash(f"默认地址已更新为 {building.name} {floor} 层 {user.default_room or ''}", "success")
    return redirect(url_for("student.addresses"))


# ---------------------------------------------------------------- 我的
@bp.route("/student/profile")
@login_required("student")
def profile():
    user = current_user()
    stats = {
        "total": Order.query.filter_by(user_id=user.id).count(),
        "signed": Order.query.filter_by(user_id=user.id, status="signed").count(),
        "pickup": Order.query.filter_by(user_id=user.id, delivery_type="pickup").count(),
    }
    return render_template("student/profile.html", user=user, stats=stats, certify_text=CERTIFY_STATUS.get(user.certify_status))


@bp.route("/notifications")
@login_required()
def notifications():
    user = current_user()
    from sqlalchemy import or_

    items = (
        Notification.query.filter(or_(Notification.user_id == user.id, Notification.role == user.role))
        .order_by(Notification.id.desc())
        .limit(50)
        .all()
    )
    for n in items:
        n.read = True
    db.session.commit()
    return render_template("notifications.html", items=items)
