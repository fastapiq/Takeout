"""JSON 接口：支付回调（幂等）、订单状态轮询、工作台计数。"""
from flask import Blueprint, jsonify, request

from ..models import DeliveryTask, Order, db
from ..services.order_service import pay_order
from ..utils import BizError, current_user, login_required

bp = Blueprint("api", __name__)


@bp.route("/pay/callback", methods=["POST"])
def pay_callback():
    """模拟聚合支付异步通知：以 pay_no 唯一索引做幂等，重复回调返回同一结果。"""
    data = request.get_json(silent=True) or request.form
    order_no = data.get("order_no")
    pay_no = data.get("pay_no")
    if not order_no:
        return jsonify({"code": 400, "message": "missing order_no"}), 400
    order = Order.query.filter_by(order_no=order_no).first()
    if not order:
        return jsonify({"code": 404, "message": "order not found"}), 404
    order, duplicated = pay_order(order, pay_no=pay_no or f"MOCK{order_no}")
    return jsonify({"code": 0, "duplicated": duplicated, "status": order.status, "order_no": order.order_no})


@bp.route("/order/<order_no>/pay", methods=["POST"])
@login_required("student")
def order_pay(order_no):
    order = Order.query.filter_by(order_no=order_no, user_id=current_user().id).first()
    if not order:
        return jsonify({"code": 404, "message": "订单不存在"}), 404
    order, duplicated = pay_order(order)
    return jsonify({"code": 0, "duplicated": duplicated, "status": order.status})


@bp.route("/order/<order_no>/status")
@login_required()
def order_status(order_no):
    user = current_user()
    order = Order.query.filter_by(order_no=order_no).first()
    if not order:
        return jsonify({"code": 404, "message": "订单不存在"}), 404
    if user.role == "student" and order.user_id != user.id:
        return jsonify({"code": 403, "message": "无权查看"}), 403
    return jsonify(
        {
            "code": 0,
            "status": order.status,
            "status_text": order.status_text,
            "eta_minutes": order.eta_minutes,
            "expect_at": order.expect_at.strftime("%H:%M") if order.expect_at else None,
            "rider": order.rider.name if order.rider else None,
            "is_late": order.is_late,
        }
    )


@bp.route("/merchant/pending")
@login_required("merchant")
def merchant_pending():
    shop = current_user().shop
    if not shop:
        return jsonify({"code": 0, "pending": 0})
    return jsonify({"code": 0, "pending": Order.query.filter_by(shop_id=shop.id, status="paid").count()})


@bp.route("/rider/tasks")
@login_required("rider")
def rider_tasks():
    from ..services.dispatch_service import rider_building_ids

    scope = rider_building_ids(current_user())
    tasks = DeliveryTask.query.filter(DeliveryTask.status == "open", DeliveryTask.building_id.in_(scope or [-1])).all()
    return jsonify(
        {
            "code": 0,
            "tasks": [
                {
                    "task_no": t.task_no,
                    "building": t.building.name,
                    "orders": t.order_count,
                    "income": t.income,
                }
                for t in tasks
            ],
        }
    )
