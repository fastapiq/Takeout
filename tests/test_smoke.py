"""端到端冒烟测试：主流程 + 关键异常分支（不依赖真实支付网关）。

用法：python tests/test_smoke.py
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import create_app  # noqa: E402
from app.models import Dish, DeliveryTask, Order, PaymentLog, Shop, User, db  # noqa: E402
from app.services.order_service import pay_order  # noqa: E402

app = create_app()
app.config["WTF_CSRF_ENABLED"] = False

PASS, FAIL = [], []


def check(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("  ✓ " if cond else "  ✗ ") + name + (f"  {extra}" if extra and not cond else ""))


def login(client, phone, password="123456", as_admin=False):
    data = {"phone": phone, "password": password}
    if as_admin:
        data["as_admin"] = "1"
    return client.post("/login", data=data, follow_redirects=True)


def main():
    app.config.update(SERVER_NAME="localhost")
    with app.app_context():
        shops = Shop.query.all()
        print(f"档口 {len(shops)} 家，订单 {Order.query.count()} 笔，用户 {User.query.count()} 人")

        # ---------------- 学生主流程
        print("\n[1] 学生下单主流程")
        c = app.test_client()
        r = login(c, "13600000001")
        check("学生登录成功", r.status_code == 200)
        r = c.get("/student/")
        check("首页可访问", r.status_code == 200 and "今天想吃点什么" in r.get_data(as_text=True))

        shop = Shop.query.filter_by(status="approved").first()
        dish = shop.dishes.first()
        stock_before = dish.stock
        r = c.post("/student/cart/add", data={"dish_id": dish.id, "qty": 2}, follow_redirects=True)
        check("加购成功", r.status_code == 200)
        r = c.get(f"/student/checkout?type=room")
        check("结算页可访问", r.status_code == 200)

        r = c.post(
            "/student/orders/create",
            data={
                "building_id": 1,
                "floor": 3,
                "room": "312",
                "delivery_type": "room",
                "remark": "少辣",
            },
            follow_redirects=False,
        )
        check("下单跳转收银台", r.status_code == 302, r.status_code)
        order_no = r.headers.get("Location", "").split("/order/")[-1].split("/")[0]

        order = Order.query.filter_by(order_no=order_no).first()
        check("订单已创建为待支付", order is not None and order.status == "pending_pay")

        dish2 = db.session.get(Dish, dish.id)
        check("下单即预占库存", dish2.stock == stock_before - 2, f"{stock_before} -> {dish2.stock}")

        r = c.post(f"/student/order/{order_no}/pay", follow_redirects=True)
        check("支付成功", r.status_code == 200 and Order.query.filter_by(order_no=order_no).first().status == "paid")

        # ---------------- 支付回调幂等
        print("\n[2] 支付回调幂等")
        db.session.refresh(order)
        pay_log_before = PaymentLog.query.count()
        pay_order(order, pay_no=f"MOCK{order_no}")
        pay_order(order, pay_no=f"MOCK{order_no}")
        check("重复回调不新增支付流水", PaymentLog.query.count() == pay_log_before, PaymentLog.query.count())
        check("重复回调不改变订单状态", order.status == "paid")

        r = c.post("/api/pay/callback", json={"order_no": order_no, "pay_no": f"MOCK{order_no}"})
        body = r.get_json()
        check("回调接口识别重复通知", r.status_code == 200 and body.get("duplicated") is True)

        # ---------------- 商家接单出餐
        print("\n[3] 商家接单与出餐")
        m = app.test_client()
        login(m, "13900000000")
        r = m.get("/merchant/")
        check("商家工作台可访问", r.status_code == 200)
        r = m.post(f"/merchant/order/{order.id}/accept", follow_redirects=True)
        db.session.refresh(order)
        check("商家接单成功", order.status == "accepted")
        r = m.post(f"/merchant/order/{order.id}/ready", follow_redirects=True)
        db.session.refresh(order)
        check("标记出餐后进入待取餐", order.status == "ready")
        check("出餐自动打包波次", order.task_id is not None)
        task = db.session.get(DeliveryTask, order.task_id)

        # ---------------- 骑手配送
        print("\n[4] 骑手波次配送与签收")
        d = app.test_client()
        login(d, "13700000000")
        r = d.get("/rider/")
        check("骑手大厅可访问", r.status_code == 200)
        r = d.post(f"/rider/task/{task.task_no}/accept", follow_redirects=True)
        check("骑手接单成功", db.session.get(DeliveryTask, task.id).status == "accepted")
        r = d.post(f"/rider/task/{task.task_no}/pickup", follow_redirects=True)
        db.session.refresh(order)
        check("批量取餐后订单进入配送中", order.status == "delivering")

        r = d.post(f"/rider/order/{order.id}/sign", data={"code": "0000"}, follow_redirects=True)
        db.session.refresh(order)
        check("错误取餐码被拒绝", order.status == "delivering")

        r = d.post(f"/rider/order/{order.id}/sign", data={"code": order.pickup_code}, follow_redirects=True)
        db.session.refresh(order)
        check("正确取餐码签收成功", order.status == "signed")

        # ---------------- 地址与起送价校验
        print("\n[5] 规则校验")
        r = c.post("/student/addresses/save", data={"building_id": 1, "floor": 9, "room": "901"}, follow_redirects=False)
        check("超楼层被拦截", r.status_code == 400, r.status_code)

        r = c.post("/student/cart/add", data={"dish_id": dish.id, "qty": 999}, follow_redirects=False)
        check("超限购数量被拦截", r.status_code == 400, r.status_code)

        # ---------------- 后台
        print("\n[6] 运营后台")
        a = app.test_client()
        login(a, "13800000000", as_admin=True)
        for path, name in [
            ("/admin/", "数据看板"),
            ("/admin/orders", "订单监控"),
            ("/admin/dispatch", "调度配置"),
            ("/admin/merchants", "商家管理"),
            ("/admin/after-sale", "投诉售后"),
            ("/admin/certify", "认证审核"),
        ]:
            r = a.get(path)
            check(f"{name}可访问", r.status_code == 200, r.status_code)

        r = a.post("/admin/dispatch/save", data={"peak_surge": "1.6", "bad_weather": "1"}, follow_redirects=True)
        check("调度配置可保存", r.status_code == 200)

        # ---------------- 退款链路
        print("\n[7] 取消与售后")
        target = Order.query.filter_by(status="paid").first()
        if target:
            r = c.get("/student/orders")
            check("订单列表可访问", r.status_code == 200)
            r = a.post(f"/admin/orders/{target.id}/refund", data={"reason": "测试退款"}, follow_redirects=True)
            db.session.refresh(target)
            check("运营手动退款成功", target.status == "refunded")

        # ---------------- 定时任务（无请求上下文）
        print("\n[8] 定时任务")
        from datetime import timedelta

        from app.jobs import job_accept_timeout
        from app.models import now

        stale = Order(
            order_no="SOTESTTIMEOUT0001",
            user_id=target.user_id if target else 1,
            shop_id=target.shop_id if target else 1,
            status="paid",
            delivery_type="room",
            goods_amount=10,
            delivery_fee=2,
            total_amount=12,
            pay_no="MOCKSTALE001",
            created_at=now() - timedelta(minutes=30),
            paid_at=now() - timedelta(minutes=30),
        )
        db.session.add(stale)
        db.session.commit()
        try:
            job_accept_timeout(app)
            db.session.refresh(stale)
            check("超时未接单任务不报错", True)
            check("超时订单被自动取消并退款", stale.status == "refunded", stale.status)
            check("自动取消写入系统日志", stale.cancel_by == "system", stale.cancel_by)
        except Exception as exc:  # noqa: BLE001
            check("超时未接单任务不报错", False, repr(exc))
        finally:
            db.session.delete(stale)
            db.session.commit()

    print("\n" + "=" * 46)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        print("失败项：" + "；".join(FAIL))
        sys.exit(1)


if __name__ == "__main__":
    main()
