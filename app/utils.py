"""通用工具：字段加密、登录鉴权、业务异常、单号生成、配置读取、日志。"""
import base64
import functools
import random
import string
from datetime import datetime

from cryptography.fernet import Fernet
from flask import current_app, g, has_request_context, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .models import Notification, OperationLog, SysConfig, User, db


# ---------------------------------------------------------------- 业务异常
class BizError(Exception):
    def __init__(self, message, code=400):
        super().__init__(message)
        self.message = message
        self.code = code


# ---------------------------------------------------------------- 加密
def _cipher():
    key = current_app.config["FIELD_KEY"]
    if isinstance(key, str):
        key = key.encode()
    return Fernet(key)


def encrypt(value):
    if value is None:
        return None
    return _cipher().encrypt(str(value).encode()).decode()


def decrypt(value):
    if not value:
        return ""
    try:
        return _cipher().decrypt(value.encode()).decode()
    except Exception:
        return ""


def mask_phone(phone):
    if not phone or len(phone) < 7:
        return "***"
    return phone[:3] + "****" + phone[-4:]


def mask_student_no(no):
    if not no:
        return ""
    if len(no) <= 4:
        return "*" * len(no)
    return no[:2] + "*" * (len(no) - 4) + no[-2:]


# ---------------------------------------------------------------- 密码
def hash_password(raw):
    return generate_password_hash(raw)


def verify_password(user, raw):
    return check_password_hash(user.password_hash, raw)


# ---------------------------------------------------------------- 单号
def gen_no(prefix, length=10):
    stamp = datetime.now().strftime("%y%m%d%H%M%S")
    tail = "".join(random.choices(string.digits, k=6))
    return f"{prefix}{stamp}{tail}"[:32]


def gen_pickup_code():
    return "".join(random.choices(string.digits, k=4))


# ---------------------------------------------------------------- 当前用户
def current_user():
    uid = session.get("uid")
    return db.session.get(User, uid) if uid else None


ROLE_NAMES = {"student": "学生", "merchant": "商家", "rider": "骑手", "admin": "运营"}


def login_required(*roles):
    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            user = current_user()
            if not user:
                if request.path.startswith("/api/"):
                    return jsonify({"code": 401, "message": "请先登录"}), 401
                return redirect(url_for("auth.login", next=request.path))
            if roles and user.role not in roles:
                if request.path.startswith("/api/"):
                    return jsonify({"code": 403, "message": "无权访问"}), 403
                need = "、".join(ROLE_NAMES.get(r, r) for r in roles)
                have = ROLE_NAMES.get(user.role, user.role)
                message = f"当前登录的是{have}账号，这个页面需要{need}账号，请退出后换号登录。"
                return render_template("error.html", code=403, message=message), 403
            return fn(*args, **kwargs)

        return wrapper

    return decorator


# ---------------------------------------------------------------- 配置项
DEFAULT_CONFIG = {
    "peak_surge": ("1.5", "爆单时段配送费系数", "17:40-18:20 等高峰时段的临时加价系数"),
    "bad_weather": ("0", "恶劣天气预案开关", "1 开启，配送费按天气系数上调并延长预估时间"),
    "weather_rate": ("2.0", "恶劣天气配送费系数", "恶劣天气下的配送费倍数"),
    "wave_interval": ("10", "波次发单间隔（分钟）", "系统按楼栋聚合订单的时间窗口"),
    "rider_unit_price": ("2.5", "骑手单均收入（元）", "按单计价基础金额"),
    "peak_subsidy": ("1.0", "高峰时段补贴（元/单）", "爆单时段每单额外补贴"),
    "task_max_orders": ("5", "单趟最大订单数", "同楼栋波次打包上限"),
    "auto_cancel_minutes": ("5", "商家接单超时自动取消（分钟）", "超过该时长未接单自动取消并退款"),
}


def get_config(key):
    conf = db.session.get(SysConfig, key)
    if conf and conf.value is not None:
        return conf.value
    return DEFAULT_CONFIG.get(key, ("", "", ""))[0]


def get_config_float(key):
    try:
        return float(get_config(key))
    except (TypeError, ValueError):
        return 0.0


def get_config_int(key):
    return int(get_config_float(key))


# ---------------------------------------------------------------- 日志 & 通知
def log_action(action, target="", detail="", actor=None):
    """写操作日志。定时任务里没有请求上下文，此时按「系统」记录。"""
    if actor is None and has_request_context():
        actor = current_user()
    db.session.add(
        OperationLog(
            actor_id=actor.id if actor else None,
            actor_name=actor.name if actor else "系统",
            role=actor.role if actor else "system",
            action=action,
            target=str(target)[:64],
            detail=str(detail)[:255],
        )
    )


def notify(user_id, title, content, level="info", role=None):
    db.session.add(Notification(user_id=user_id, role=role, title=title, content=content, level=level))


def notify_role(role, title, content, level="info"):
    db.session.add(Notification(user_id=None, role=role, title=title, content=content, level=level))


def unread_count(user):
    if not user:
        return 0
    from sqlalchemy import or_

    return Notification.query.filter(
        or_(Notification.user_id == user.id, Notification.role == user.role), Notification.read.is_(False)
    ).count()


# ---------------------------------------------------------------- 模板辅助
def register_template_helpers(app):
    @app.template_filter("money")
    def money(v):
        try:
            return f"{float(v):.2f}"
        except (TypeError, ValueError):
            return "0.00"

    @app.template_filter("dt")
    def dt(v, fmt="%m-%d %H:%M"):
        return v.strftime(fmt) if v else "—"

    @app.template_filter("ago")
    def ago(v):
        if not v:
            return "—"
        delta = int((datetime.now() - v).total_seconds())
        if delta < 60:
            return "刚刚" if delta < 0 else f"{delta}秒前"
        if delta < 3600:
            return f"{delta // 60}分钟前"
        return v.strftime("%m-%d %H:%M")

    @app.context_processor
    def inject_globals():
        user = current_user()
        return {
            "current_user": user,
            "unread": unread_count(user),
            "ROLE_NAME": __import__("app.models", fromlist=["ROLE_NAME"]).ROLE_NAME,
        }
