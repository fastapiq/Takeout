from datetime import datetime, timedelta

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from ..models import Building, DeliveryTask, Order, RiderScope, RiderShift, db, now
from ..services.dispatch_service import (
    pack_wave,
    rider_accept_task,
    rider_building_ids,
    rider_on_shift,
    rider_pickup,
    rider_sign,
    transfer_task,
)
from ..utils import BizError, current_user, get_config_float, login_required

bp = Blueprint("rider", __name__)


@bp.route("/")
@login_required("rider")
def hall():
    rider = current_user()
    scope = rider_building_ids(rider)
    tasks = (
        DeliveryTask.query.filter(DeliveryTask.status == "open", DeliveryTask.building_id.in_(scope or [-1]))
        .order_by(DeliveryTask.id.desc())
        .limit(30)
        .all()
    )
    other = (
        DeliveryTask.query.filter(DeliveryTask.status == "open", ~DeliveryTask.building_id.in_(scope or [-1]))
        .order_by(DeliveryTask.id.desc())
        .limit(10)
        .all()
    )
    shift = rider_on_shift(rider)
    today_income = sum(
        t.income or 0 for t in DeliveryTask.query.filter(DeliveryTask.rider_id == rider.id, DeliveryTask.status == "delivered").all()
    )
    return render_template(
        "rider/hall.html", tasks=tasks, other=other, shift=shift, today_income=round(today_income, 2), scopes=scope
    )


@bp.route("/tasks")
@login_required("rider")
def tasks():
    rider = current_user()
    active = (
        DeliveryTask.query.filter(DeliveryTask.rider_id == rider.id, DeliveryTask.status.in_(["accepted", "picked"]))
        .order_by(DeliveryTask.id.desc())
        .all()
    )
    done = (
        DeliveryTask.query.filter(DeliveryTask.rider_id == rider.id, DeliveryTask.status == "delivered")
        .order_by(DeliveryTask.id.desc())
        .limit(20)
        .all()
    )
    return render_template("rider/tasks.html", active=active, done=done)


@bp.route("/task/<task_no>")
@login_required("rider")
def task_detail(task_no):
    task = DeliveryTask.query.filter_by(task_no=task_no).first_or_404()
    return render_template("rider/task_detail.html", task=task)


@bp.route("/task/<task_no>/accept", methods=["POST"])
@login_required("rider")
def accept(task_no):
    task = DeliveryTask.query.filter_by(task_no=task_no).first_or_404()
    rider_accept_task(task, current_user())
    flash("接单成功，请按楼栋路线取餐", "success")
    return redirect(url_for("rider.task_detail", task_no=task_no))


@bp.route("/task/<task_no>/pickup", methods=["POST"])
@login_required("rider")
def pickup(task_no):
    task = DeliveryTask.query.filter_by(task_no=task_no).first_or_404()
    rider_pickup(task, current_user())
    flash(f"已批量取餐 {task.order_count} 单", "success")
    return redirect(url_for("rider.task_detail", task_no=task_no))


@bp.route("/task/<task_no>/transfer", methods=["POST"])
@login_required("rider")
def transfer(task_no):
    task = DeliveryTask.query.filter_by(task_no=task_no).first_or_404()
    if task.rider_id != current_user().id:
        raise BizError("这不是你的任务")
    transfer_task(task, current_user(), request.form.get("reason") or "出餐超时转单")
    flash("已申请转单" + ("，已升级运营人工调度" if task.transfer_count >= 2 else ""), "warn")
    return redirect(url_for("rider.hall"))


@bp.route("/order/<int:order_id>/sign", methods=["POST"])
@login_required("rider")
def sign(order_id):
    order = db.session.get(Order, order_id) or abort(404)
    rider_sign(order, current_user(), code=request.form.get("code"), photo=request.form.get("photo"))
    flash("签收成功", "success")
    return redirect(request.referrer or url_for("rider.tasks"))


@bp.route("/income")
@login_required("rider")
def income():
    rider = current_user()
    done = DeliveryTask.query.filter_by(rider_id=rider.id, status="delivered").order_by(DeliveryTask.id.desc()).all()
    today = datetime.now().date()
    today_tasks = [t for t in done if t.signed_at and t.signed_at.date() == today]
    week_start = today - timedelta(days=today.weekday())
    week_tasks = [t for t in done if t.signed_at and t.signed_at.date() >= week_start]
    stats = {
        "today": round(sum(t.income or 0 for t in today_tasks), 2),
        "today_orders": sum(t.order_count or 0 for t in today_tasks),
        "week": round(sum(t.income or 0 for t in week_tasks), 2),
        "total": round(sum(t.income or 0 for t in done), 2),
        "unit": get_config_float("rider_unit_price"),
    }
    return render_template("rider/income.html", stats=stats, tasks=done[:30])


@bp.route("/shift")
@login_required("rider")
def shift():
    rider = current_user()
    shifts = RiderShift.query.filter_by(rider_id=rider.id).order_by(RiderShift.id.desc()).limit(10).all()
    buildings = Building.query.filter_by(enabled=True).all()
    scopes = rider_building_ids(rider)
    return render_template("rider/shift.html", shifts=shifts, buildings=buildings, scopes=scopes, today=datetime.now().date())


@bp.route("/shift/save", methods=["POST"])
@login_required("rider")
def shift_save():
    rider = current_user()
    day = request.form.get("work_date") or datetime.now().strftime("%Y-%m-%d")
    start = request.form.get("start_time") or "11:00"
    end = request.form.get("end_time") or "12:00"
    try:
        work_date = datetime.strptime(day, "%Y-%m-%d").date()
    except ValueError:
        raise BizError("日期格式不正确")
    db.session.add(RiderShift(rider_id=rider.id, work_date=work_date, start_time=start, end_time=end))
    log_action("报名班次", rider.name, f"{day} {start}-{end}", actor=rider)
    db.session.commit()
    flash("班次报名成功", "success")
    return redirect(url_for("rider.shift"))


@bp.route("/scope/save", methods=["POST"])
@login_required("rider")
def scope_save():
    rider = current_user()
    ids = [int(x) for x in request.form.getlist("building_ids") if x.isdigit()]
    if len(ids) > 2:
        raise BizError("一人最多绑定 2 栋楼，保证单趟密度")
    RiderScope.query.filter_by(rider_id=rider.id).delete()
    for bid in ids:
        db.session.add(RiderScope(rider_id=rider.id, building_id=bid))
    db.session.commit()
    flash("负责楼栋已更新", "success")
    return redirect(url_for("rider.shift"))


@bp.route("/pack", methods=["POST"])
@login_required("rider")
def pack():
    building_id = request.form.get("building_id", type=int)
    if building_id:
        pack_wave(building_id)
    flash("已尝试按楼栋打包波次", "success")
    return redirect(url_for("rider.hall"))
