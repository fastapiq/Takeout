from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from ..models import CERTIFY_STATUS, User, db, now
from ..utils import BizError, current_user, decrypt, encrypt, hash_password, log_action, mask_phone, verify_password

bp = Blueprint("auth", __name__)

ROLE_HOME = {"student": "student.index", "merchant": "merchant.dashboard", "rider": "rider.hall", "admin": "admin.dashboard"}


def home_for(user):
    return url_for(ROLE_HOME.get(user.role, "student.index"))


@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        phone = (request.form.get("phone") or "").strip()
        password = request.form.get("password") or ""
        want_admin = request.form.get("as_admin") == "1"
        if not phone or not password:
            return render_template("auth/login.html", error="请输入手机号和密码", phone=phone, as_admin=want_admin)
        user = None
        query = User.query.filter_by(role="admin") if want_admin else User.query
        for candidate in query.all():
            if decrypt(candidate.phone_cipher) == phone and verify_password(candidate, password):
                user = candidate
                break
        if not user:
            return render_template("auth/login.html", error="手机号或密码不正确", phone=phone, as_admin=want_admin)
        if want_admin and user.role != "admin":
            return render_template("auth/login.html", error="该账号不是运营账号", phone=phone, as_admin=True)
        session.clear()
        session["uid"] = user.id
        session.permanent = True
        log_action("登录", user.name, f"{user.role} 登录成功", actor=user)
        db.session.commit()
        return redirect(request.args.get("next") or home_for(user))
    return render_template("auth/login.html", as_admin=request.args.get("admin") == "1")


@bp.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        phone = (request.form.get("phone") or "").strip()
        password = request.form.get("password") or ""
        name = (request.form.get("name") or "同学").strip()
        role = request.form.get("role") or "student"
        if role not in ("student", "rider"):
            role = "student"
        if len(phone) != 11 or not phone.isdigit():
            return render_template("auth/register.html", error="请输入 11 位手机号", phone=phone, name=name)
        if len(password) < 6:
            return render_template("auth/register.html", error="密码至少 6 位", phone=phone, name=name)
        if any(decrypt(u.phone_cipher) == phone for u in User.query.all()):
            return render_template("auth/register.html", error="该手机号已注册", phone=phone, name=name)
        user = User(
            phone_cipher=encrypt(phone),
            phone_tail=phone[-4:],
            password_hash=hash_password(password),
            name=name or "同学",
            role=role,
            certify_status="none",
            avatar="🙂" if role == "student" else "🛵",
        )
        db.session.add(user)
        db.session.commit()
        session.clear()
        session["uid"] = user.id
        flash("注册成功，请完成学号认证后下单" if role == "student" else "注册成功，请绑定负责楼栋与班次", "success")
        return redirect(home_for(user))
    return render_template("auth/register.html")


@bp.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))


@bp.route("/landing")
def landing_check():
    return redirect(url_for("index"))


@bp.route("/certify", methods=["POST"])
def certify():
    user = current_user()
    if not user:
        return redirect(url_for("auth.login"))
    student_no = (request.form.get("student_no") or "").strip()
    photo = (request.form.get("cert_photo") or "").strip()
    if len(student_no) < 6:
        flash("学号格式不正确", "error")
        return redirect(request.referrer or url_for("student.profile"))
    user.student_no_cipher = encrypt(student_no)
    user.certify_status = "pending"
    user.certify_note = photo or "校园卡照片已上传"
    log_action("提交认证", user.name, f"学号 {mask_phone(student_no)}", actor=user)
    db.session.commit()
    flash("认证资料已提交，运营审核通过后即可下单", "success")
    return redirect(request.referrer or url_for("student.profile"))


@bp.route("/certify/demo-approve", methods=["POST"])
def demo_approve():
    """演示用：跳过人工审核，模拟运营 30 秒内通过认证。"""
    user = current_user()
    if user and user.certify_status == "pending":
        user.certify_status = "approved"
        db.session.commit()
        flash("模拟运营审核通过，认证成功", "success")
    return redirect(request.referrer or url_for("student.profile"))
