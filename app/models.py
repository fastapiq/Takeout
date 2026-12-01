"""数据模型：严格对应 PRD 附录「核心数据表」并补充状态与审计字段。"""
from datetime import datetime

from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()


def now():
    return datetime.now()


# ---------------------------------------------------------------- 状态字典
ORDER_STATUS = {
    "pending_pay": "待支付",
    "paid": "待接单",
    "accepted": "商家已接单",
    "ready": "待取餐",
    "delivering": "配送中",
    "signed": "已签收",
    "cancelled": "已取消",
    "refunded": "已退款",
}

# 订单状态机：禁止跨状态直接改写（PRD：状态以订单主表为准）
ORDER_FLOW = {
    "pending_pay": {"paid", "cancelled"},
    "paid": {"accepted", "cancelled", "refunded"},
    "accepted": {"ready", "refunded", "cancelled"},
    "ready": {"delivering", "refunded"},
    "delivering": {"signed", "refunded"},
    "signed": {"refunded"},
    "cancelled": set(),
    "refunded": set(),
}

TASK_STATUS = {"open": "待接单", "accepted": "已接单", "picked": "配送中", "delivered": "已送达"}
AFTER_SALE_STATUS = {"pending": "待处理", "approved": "已通过", "rejected": "已驳回", "closed": "已关闭"}
ROLE_NAME = {"student": "学生", "merchant": "商家", "rider": "骑手", "admin": "运营"}
CERTIFY_STATUS = {"none": "未认证", "pending": "审核中", "approved": "已认证", "rejected": "已驳回"}

# 评价标签：键存库，中文展示
REVIEW_TAGS = {
    "taste": "口味好",
    "portion": "分量足",
    "speed": "出餐快",
    "pack": "包装干净",
    "price": "性价比高",
    "cold": "送达偏凉",
    "slow": "出餐慢",
}


# ---------------------------------------------------------------- 楼栋与自提点
class Building(db.Model):
    __tablename__ = "building"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(32), nullable=False, unique=True)
    floors = db.Column(db.Integer, nullable=False, default=6)
    zone = db.Column(db.String(32), default="东区")
    enabled = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=now)

    points = db.relationship("PickupPoint", backref="building", lazy="dynamic")


class PickupPoint(db.Model):
    __tablename__ = "pickup_point"
    id = db.Column(db.Integer, primary_key=True)
    building_id = db.Column(db.Integer, db.ForeignKey("building.id"), nullable=False)
    code = db.Column(db.String(32), nullable=False, unique=True)
    location = db.Column(db.String(128), default="一楼架空层")
    available_time = db.Column(db.String(64), default="10:00-22:00")
    enabled = db.Column(db.Boolean, default=True)


# ---------------------------------------------------------------- 用户
class User(db.Model):
    __tablename__ = "user"
    id = db.Column(db.Integer, primary_key=True)
    phone_cipher = db.Column(db.String(255), nullable=False)
    phone_tail = db.Column(db.String(8), nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    name = db.Column(db.String(32), default="同学")
    role = db.Column(db.String(16), default="student", index=True)
    student_no_cipher = db.Column(db.String(255))
    certify_status = db.Column(db.String(16), default="none")
    certify_note = db.Column(db.String(255))
    default_building_id = db.Column(db.Integer, db.ForeignKey("building.id"))
    default_floor = db.Column(db.Integer, default=3)
    default_room = db.Column(db.String(16))
    avatar = db.Column(db.String(64), default="🙂")
    status = db.Column(db.String(16), default="active")
    created_at = db.Column(db.DateTime, default=now)

    default_building = db.relationship("Building")
    shop = db.relationship("Shop", backref="owner", uselist=False)


class RiderScope(db.Model):
    """骑手绑定负责楼栋，超出范围不可接单。"""

    __tablename__ = "rider_scope"
    id = db.Column(db.Integer, primary_key=True)
    rider_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    building_id = db.Column(db.Integer, db.ForeignKey("building.id"), nullable=False)
    building = db.relationship("Building")


class RiderShift(db.Model):
    """班次报名：课余 1 小时一个班次。"""

    __tablename__ = "rider_shift"
    id = db.Column(db.Integer, primary_key=True)
    rider_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    work_date = db.Column(db.Date, nullable=False)
    start_time = db.Column(db.String(8), nullable=False)
    end_time = db.Column(db.String(8), nullable=False)
    created_at = db.Column(db.DateTime, default=now)


# ---------------------------------------------------------------- 店铺与菜品
class Shop(db.Model):
    __tablename__ = "shop"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(64), nullable=False)
    owner_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    category = db.Column(db.String(32), default="食堂档口")
    emoji = db.Column(db.String(16), default="🍚")
    status = db.Column(db.String(16), default="pending", index=True)  # pending/approved/suspended
    license_no = db.Column(db.String(64))
    health_no = db.Column(db.String(64))
    open_time = db.Column(db.String(8), default="10:00")
    close_time = db.Column(db.String(8), default="21:00")
    slot_limit = db.Column(db.Integer, default=12)  # 每 10 分钟可接单上限
    fee_rate = db.Column(db.Float, default=0.05)  # 服务费费率
    notice = db.Column(db.String(255), default="现炒现做，出餐约 8 分钟")
    sort_weight = db.Column(db.Integer, default=0)  # 首页人工排序
    created_at = db.Column(db.DateTime, default=now)

    dishes = db.relationship("Dish", backref="shop", lazy="dynamic")
    scopes = db.relationship("ShopBuilding", backref="shop", lazy="dynamic")


class ShopBuilding(db.Model):
    """店铺可送达楼栋，起送价与配送费按楼栋分档。"""

    __tablename__ = "shop_building"
    id = db.Column(db.Integer, primary_key=True)
    shop_id = db.Column(db.Integer, db.ForeignKey("shop.id"), nullable=False, index=True)
    building_id = db.Column(db.Integer, db.ForeignKey("building.id"), nullable=False)
    min_price = db.Column(db.Float, default=10.0)
    delivery_fee = db.Column(db.Float, default=2.0)
    eta_minutes = db.Column(db.Integer, default=25)
    building = db.relationship("Building")


class Dish(db.Model):
    __tablename__ = "dish"
    id = db.Column(db.Integer, primary_key=True)
    shop_id = db.Column(db.Integer, db.ForeignKey("shop.id"), nullable=False, index=True)
    name = db.Column(db.String(64), nullable=False)
    price = db.Column(db.Float, nullable=False)
    stock = db.Column(db.Integer, default=100)
    sold = db.Column(db.Integer, default=0)
    limit_per_order = db.Column(db.Integer, default=5)
    status = db.Column(db.String(16), default="on")  # on/off
    spec = db.Column(db.String(64), default="标准份")
    description = db.Column(db.String(255))
    emoji = db.Column(db.String(16), default="🍱")
    sort_weight = db.Column(db.Integer, default=0)

    @property
    def sold_out(self):
        return self.stock <= 0 or self.status != "on"


# ---------------------------------------------------------------- 订单
class Order(db.Model):
    __tablename__ = "order"
    id = db.Column(db.Integer, primary_key=True)
    order_no = db.Column(db.String(32), unique=True, nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    shop_id = db.Column(db.Integer, db.ForeignKey("shop.id"), nullable=False, index=True)
    status = db.Column(db.String(16), default="pending_pay", index=True)

    building_id = db.Column(db.Integer, db.ForeignKey("building.id"))
    pickup_point_id = db.Column(db.Integer, db.ForeignKey("pickup_point.id"))
    floor = db.Column(db.Integer)
    room = db.Column(db.String(16))
    delivery_type = db.Column(db.String(16), default="room")  # room/pickup

    goods_amount = db.Column(db.Float, default=0)
    delivery_fee = db.Column(db.Float, default=0)
    discount_amount = db.Column(db.Float, default=0)
    service_fee = db.Column(db.Float, default=0)
    total_amount = db.Column(db.Float, default=0)

    remark = db.Column(db.String(255))
    pay_no = db.Column(db.String(64), index=True)
    pay_channel = db.Column(db.String(16), default="mock")
    eta_minutes = db.Column(db.Integer, default=25)
    expect_at = db.Column(db.DateTime)

    rider_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    task_id = db.Column(db.Integer, db.ForeignKey("delivery_task.id"), index=True)
    transfer_count = db.Column(db.Integer, default=0)

    pickup_code = db.Column(db.String(8))
    signed_way = db.Column(db.String(16))
    signed_photo = db.Column(db.String(255))

    cancel_reason = db.Column(db.String(255))
    cancel_by = db.Column(db.String(16))
    reminded = db.Column(db.Boolean, default=False)
    late_notified = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=now, index=True)
    paid_at = db.Column(db.DateTime)
    accepted_at = db.Column(db.DateTime)
    ready_at = db.Column(db.DateTime)
    picked_at = db.Column(db.DateTime)
    signed_at = db.Column(db.DateTime)
    cancelled_at = db.Column(db.DateTime)

    user = db.relationship("User", foreign_keys=[user_id])
    shop = db.relationship("Shop")
    building = db.relationship("Building")
    pickup_point = db.relationship("PickupPoint")
    rider = db.relationship("User", foreign_keys=[rider_id])
    items = db.relationship("OrderItem", backref="order", lazy="select", cascade="all, delete-orphan")

    @property
    def status_text(self):
        return ORDER_STATUS.get(self.status, self.status)

    @property
    def minutes_since_paid(self):
        if not self.paid_at:
            return 0
        return int((now() - self.paid_at).total_seconds() // 60)

    @property
    def is_late(self):
        return bool(self.expect_at and now() > self.expect_at and self.status in {"paid", "accepted", "ready", "delivering"})


class OrderItem(db.Model):
    __tablename__ = "order_item"
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey("order.id"), nullable=False, index=True)
    dish_id = db.Column(db.Integer, db.ForeignKey("dish.id"))
    name = db.Column(db.String(64))
    spec = db.Column(db.String(64))
    price = db.Column(db.Float, default=0)
    qty = db.Column(db.Integer, default=1)

    @property
    def subtotal(self):
        return round(self.price * self.qty, 2)


class PaymentLog(db.Model):
    """支付回调日志，pay_no 唯一索引做幂等。"""

    __tablename__ = "payment_log"
    id = db.Column(db.Integer, primary_key=True)
    pay_no = db.Column(db.String(64), unique=True, nullable=False)
    order_no = db.Column(db.String(32), index=True)
    amount = db.Column(db.Float, default=0)
    source = db.Column(db.String(16), default="mock")
    payload = db.Column(db.String(255))
    created_at = db.Column(db.DateTime, default=now)


class DeliveryTask(db.Model):
    """配送单：一班次绑定 1—2 栋楼，同楼订单打包成一趟。"""

    __tablename__ = "delivery_task"
    id = db.Column(db.Integer, primary_key=True)
    task_no = db.Column(db.String(32), unique=True, nullable=False)
    rider_id = db.Column(db.Integer, db.ForeignKey("user.id"), index=True)
    building_id = db.Column(db.Integer, db.ForeignKey("building.id"), nullable=False, index=True)
    status = db.Column(db.String(16), default="open", index=True)
    wave = db.Column(db.String(16))
    order_count = db.Column(db.Integer, default=0)
    income = db.Column(db.Float, default=0)
    distance_km = db.Column(db.Float, default=0.4)
    created_at = db.Column(db.DateTime, default=now, index=True)
    accepted_at = db.Column(db.DateTime)
    picked_at = db.Column(db.DateTime)
    signed_at = db.Column(db.DateTime)
    transfer_count = db.Column(db.Integer, default=0)
    surged = db.Column(db.Boolean, default=False)

    building = db.relationship("Building")
    rider = db.relationship("User")
    orders = db.relationship("Order", backref="task", lazy="select", foreign_keys="Order.task_id")

    @property
    def status_text(self):
        return TASK_STATUS.get(self.status, self.status)


class AfterSale(db.Model):
    __tablename__ = "after_sale"
    id = db.Column(db.Integer, primary_key=True)
    ticket_no = db.Column(db.String(32), unique=True, nullable=False)
    order_id = db.Column(db.Integer, db.ForeignKey("order.id"), nullable=False, index=True)
    type = db.Column(db.String(16), default="refund")  # refund/dispute/dispatch
    status = db.Column(db.String(16), default="pending", index=True)
    reason = db.Column(db.String(255))
    user_evidence = db.Column(db.String(255))
    rider_evidence = db.Column(db.String(255))
    handler_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    result = db.Column(db.String(255))
    duty = db.Column(db.String(16))  # user/rider/merchant/platform
    created_at = db.Column(db.DateTime, default=now)
    deadline_at = db.Column(db.DateTime)
    handled_at = db.Column(db.DateTime)

    order = db.relationship("Order")


class Review(db.Model):
    """订单评价：一单一评，商家可回复，运营可隐藏违规内容。"""

    __tablename__ = "review"
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey("order.id"), unique=True, nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    shop_id = db.Column(db.Integer, db.ForeignKey("shop.id"), nullable=False, index=True)
    rider_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    rating = db.Column(db.Integer, nullable=False, index=True)  # 1—5 分
    tags = db.Column(db.String(128))  # 逗号分隔的标签键
    content = db.Column(db.String(255))
    images = db.Column(db.String(255))
    reply = db.Column(db.String(255))
    replied_at = db.Column(db.DateTime)
    hidden = db.Column(db.Boolean, default=False, index=True)
    created_at = db.Column(db.DateTime, default=now, index=True)

    order = db.relationship("Order", backref=db.backref("review", uselist=False))
    user = db.relationship("User", foreign_keys=[user_id])
    shop = db.relationship("Shop", backref=db.backref("reviews", lazy="dynamic"))
    rider = db.relationship("User", foreign_keys=[rider_id])

    @property
    def tag_list(self):
        return [REVIEW_TAGS.get(t, t) for t in (self.tags or "").split(",") if t]

    @property
    def stars(self):
        return "★" * (self.rating or 0) + "☆" * (5 - (self.rating or 0))


class Notification(db.Model):
    __tablename__ = "notification"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), index=True)
    role = db.Column(db.String(16))
    title = db.Column(db.String(64))
    content = db.Column(db.String(255))
    level = db.Column(db.String(16), default="info")  # info/warn/danger
    read = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=now)


class SysConfig(db.Model):
    """调度配置：楼栋运力、波次时间、临时配送费系数、恶劣天气开关。"""

    __tablename__ = "sys_config"
    key = db.Column(db.String(64), primary_key=True)
    value = db.Column(db.String(255))
    label = db.Column(db.String(64))
    description = db.Column(db.String(255))


class OperationLog(db.Model):
    __tablename__ = "operation_log"
    id = db.Column(db.Integer, primary_key=True)
    actor_id = db.Column(db.Integer)
    actor_name = db.Column(db.String(32))
    role = db.Column(db.String(16))
    action = db.Column(db.String(64))
    target = db.Column(db.String(64))
    detail = db.Column(db.String(255))
    created_at = db.Column(db.DateTime, default=now, index=True)
