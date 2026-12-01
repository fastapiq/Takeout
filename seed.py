"""初始化演示数据：python seed.py --reset

覆盖试点范围：3 栋宿舍楼 + 1 个食堂档口群 + 3 家校门口商家。
"""
import sys
from datetime import datetime, timedelta

from app import create_app
from app.models import (
    AfterSale,
    Building,
    DeliveryTask,
    Dish,
    Order,
    OrderItem,
    PickupPoint,
    Review,
    RiderScope,
    RiderShift,
    Shop,
    ShopBuilding,
    SysConfig,
    User,
    db,
    now,
)
from app.utils import DEFAULT_CONFIG, encrypt, gen_no, gen_pickup_code, hash_password

app = create_app()

PASSWORD = "123456"

BUILDINGS = [
    ("1栋", 6, "东区"),
    ("2栋", 6, "东区"),
    ("3栋", 8, "西区"),
]

SHOPS = [
    {
        "name": "一食堂 · 川湘小炒",
        "emoji": "🍳",
        "category": "食堂档口",
        "open": "10:00",
        "close": "20:30",
        "notice": "现炒现做，高峰出餐约 10 分钟",
        "sort": 30,
        "dishes": [
            ("小炒黄牛肉", 16, 60, "标准份", "🍖", 20),
            ("番茄炒蛋盖饭", 12, 80, "标准份", "🍅", 18),
            ("青椒肉丝盖饭", 13, 70, "标准份", "🌶️", 16),
            ("香辣鸡腿饭", 15, 50, "标准份", "🍗", 22),
            ("紫菜蛋花汤", 3, 100, "小碗", "🥣", 10),
        ],
    },
    {
        "name": "校门口 · 老王麻辣烫",
        "emoji": "🍲",
        "category": "校门口小店",
        "open": "10:30",
        "close": "22:00",
        "notice": "自选称重，另有套餐",
        "sort": 20,
        "dishes": [
            ("麻辣烫小份套餐", 14, 40, "小份", "🥘", 18),
            ("麻辣烫大份套餐", 18, 40, "大份", "🍜", 16),
            ("酸梅汤", 4, 80, "500ml", "🥤", 8),
        ],
    },
    {
        "name": "夜宵档 · 炒粉炒面",
        "emoji": "🍜",
        "category": "夜宵",
        "open": "18:00",
        "close": "23:30",
        "notice": "夜宵时段配送费略高",
        "sort": 10,
        "dishes": [
            ("干炒牛河", 15, 40, "标准份", "🍝", 15),
            ("鸡蛋炒面", 11, 60, "标准份", "🍜", 12),
            ("烤肠", 3, 100, "1 根", "🌭", 6),
        ],
    },
]


def reset():
    db.drop_all()
    db.create_all()


def seed():
    if User.query.count():
        print("数据已存在，如需重建请加 --reset")
        return

    # ---------------- 楼栋与自提点
    buildings = []
    for name, floors, zone in BUILDINGS:
        b = Building(name=name, floors=floors, zone=zone)
        db.session.add(b)
        db.session.flush()
        buildings.append(b)
        for idx in range(1, 3):
            db.session.add(
                PickupPoint(
                    building_id=b.id,
                    code=f"{name[0]}-{idx:02d}",
                    location=f"{name} 一楼架空层 {'东侧' if idx == 1 else '西侧'}取餐柜",
                    available_time="10:00-22:30",
                )
            )

    # ---------------- 运营
    admin = User(
        phone_cipher=encrypt("13800000000"),
        phone_tail="0000",
        password_hash=hash_password(PASSWORD),
        name="运营小周",
        role="admin",
        avatar="🧑‍💼",
    )
    db.session.add(admin)

    # ---------------- 商家
    merchants = []
    for idx, item in enumerate(SHOPS):
        user = User(
            phone_cipher=encrypt(f"1390000000{idx}"),
            phone_tail=f"000{idx}",
            password_hash=hash_password(PASSWORD),
            name=f"{item['name']}店长",
            role="merchant",
            avatar=item["emoji"],
            certify_status="approved",
        )
        db.session.add(user)
        db.session.flush()
        shop = Shop(
            name=item["name"],
            owner_id=user.id,
            category=item["category"],
            emoji=item["emoji"],
            status="approved",
            open_time=item["open"],
            close_time=item["close"],
            notice=item["notice"],
            sort_weight=item["sort"],
            slot_limit=12,
            fee_rate=0.05,
            license_no=f"LIC{1000 + idx}",
            health_no=f"HC{2000 + idx}",
        )
        db.session.add(shop)
        db.session.flush()
        merchants.append(shop)
        for b in buildings:
            db.session.add(
                ShopBuilding(
                    shop_id=shop.id,
                    building_id=b.id,
                    min_price=12 if b.name == "3栋" else 10,
                    delivery_fee=2.0 if b.name != "3栋" else 3.0,
                    eta_minutes=25 if b.name != "3栋" else 32,
                )
            )
        for name, price, stock, spec, emoji, weight in item["dishes"]:
            db.session.add(
                Dish(shop_id=shop.id, name=name, price=price, stock=stock, spec=spec, emoji=emoji, sort_weight=weight)
            )

    # ---------------- 骑手
    riders = []
    for idx in range(2):
        rider = User(
            phone_cipher=encrypt(f"1370000000{idx}"),
            phone_tail=f"500{idx}",
            password_hash=hash_password(PASSWORD),
            name=["骑手小李", "骑手阿豪"][idx],
            role="rider",
            avatar="🛵",
            certify_status="approved",
        )
        db.session.add(rider)
        db.session.flush()
        riders.append(rider)
        db.session.add(RiderScope(rider_id=rider.id, building_id=buildings[idx].id))
        db.session.add(
            RiderShift(
                rider_id=rider.id,
                work_date=datetime.now().date(),
                start_time="00:00",
                end_time="23:59",
            )
        )

    # ---------------- 学生
    student = User(
        phone_cipher=encrypt("13600000001"),
        phone_tail="0001",
        password_hash=hash_password(PASSWORD),
        name="林同学",
        role="student",
        student_no_cipher=encrypt("2021030101"),
        certify_status="approved",
        default_building_id=buildings[0].id,
        avatar="🧑‍🎓",
    )
    db.session.add(student)

    student2 = User(
        phone_cipher=encrypt("13600000002"),
        phone_tail="0002",
        password_hash=hash_password(PASSWORD),
        name="陈同学",
        role="student",
        student_no_cipher=encrypt("2021030102"),
        certify_status="approved",
        default_building_id=buildings[0].id,
        avatar="👩‍🎓",
    )
    db.session.add(student2)
    db.session.flush()

    # ---------------- 调度配置
    for key, (value, label, desc) in DEFAULT_CONFIG.items():
        db.session.add(SysConfig(key=key, value=value, label=label, description=desc))

    # ---------------- 历史订单（用于看板与履约时长分布）
    dishes = Dish.query.all()
    signed_orders = []
    for i in range(14):
        shop = merchants[i % len(merchants)]
        shop_dishes = [d for d in dishes if d.shop_id == shop.id][:2]
        created = now() - timedelta(days=(i % 6), minutes=30 + i * 7)
        goods = sum(d.price for d in shop_dishes)
        order = Order(
            order_no=gen_no("SO"),
            user_id=student.id if i % 2 == 0 else student2.id,
            shop_id=shop.id,
            status="signed",
            building_id=buildings[0].id,
            floor=3 + (i % 3),
            room=f"{300 + i}",
            delivery_type="room" if i % 3 else "pickup",
            goods_amount=goods + 4,
            delivery_fee=0 if i % 3 == 0 else 2,
            service_fee=round((goods + 4) * 0.05, 2),
            total_amount=goods + 4 + (0 if i % 3 == 0 else 2),
            eta_minutes=25 + (i % 4) * 3,
            pay_no=f"MOCKSEED{i:03d}",
            pickup_code=gen_pickup_code(),
            created_at=created,
            paid_at=created,
            accepted_at=created + timedelta(minutes=1 + i % 3),
            ready_at=created + timedelta(minutes=8 + i % 5),
            picked_at=created + timedelta(minutes=12 + i % 5),
            signed_at=created + timedelta(minutes=18 + i % 12),
            expect_at=created + timedelta(minutes=25),
            signed_way="取餐码",
        )
        db.session.add(order)
        db.session.flush()
        signed_orders.append(order)
        for d in shop_dishes:
            db.session.add(OrderItem(order_id=order.id, dish_id=d.id, name=d.name, spec=d.spec, price=d.price, qty=1))

    # ---------------- 历史评价（R09：让首页/店铺页/看板有真实评分）
    review_samples = [
        (5, "taste,portion,speed", "牛肉给得足，出餐也快，饭点二十分钟就送到楼下了", "谢谢认可，欢迎常来！"),
        (5, "taste,pack", "汤汁没洒，包装很稳，味道和店里一样", "感谢支持，我们会继续把包装做好～"),
        (4, "speed,price", "比食堂便宜一点，送得也快，就是分量稍小", "收到，已经在调整分量了"),
        (4, "taste", "口味不错，下次想试试别的盖饭", None),
        (5, "portion,speed", "四个人一起点的，一趟就送上来了，很方便", "谢谢同学，楼栋集中配送确实快"),
        (3, "cold", "到的时候有点凉了，可能是等波次久了一点", "抱歉，高峰期我们会提前出餐"),
        (4, "pack,price", "包装干净，价格实惠", None),
        (5, "taste,portion", "川湘口味很正，辣度刚好", "多谢支持！"),
        (2, "slow,cold", "等了快四十分钟，饭也凉了", "非常抱歉，当天骑手不足，已加派人力"),
        (4, "taste,speed", "整体满意，汤稍微咸了点", None),
        (5, "taste,portion,speed,pack", "第一次点就很惊喜，会回购", "感谢，欢迎再来～"),
    ]
    for idx, order in enumerate(signed_orders[: len(review_samples)]):
        rating, tags, content, reply = review_samples[idx]
        created = (order.signed_at or order.created_at) + timedelta(minutes=5 + idx * 2)
        db.session.add(
            Review(
                order_id=order.id,
                user_id=order.user_id,
                shop_id=order.shop_id,
                rider_id=None,
                rating=rating,
                tags=tags,
                content=content,
                reply=reply,
                replied_at=created + timedelta(minutes=20) if reply else None,
                created_at=created,
            )
        )

    # ---------------- 待处理场景（让三端一登录就有内容）
    # 1) 待接单
    shop = merchants[0]
    d1, d2 = [d for d in dishes if d.shop_id == shop.id][:2]
    pending = Order(
        order_no=gen_no("SO"),
        user_id=student2.id,
        shop_id=shop.id,
        status="paid",
        building_id=buildings[0].id,
        floor=4,
        room="412",
        delivery_type="room",
        goods_amount=d1.price + d2.price,
        delivery_fee=2,
        service_fee=round((d1.price + d2.price) * 0.05, 2),
        total_amount=d1.price + d2.price + 2,
        eta_minutes=25,
        pay_no="MOCKPENDING01",
        pickup_code=gen_pickup_code(),
        paid_at=now() - timedelta(minutes=2),
        expect_at=now() + timedelta(minutes=23),
        remark="少辣",
    )
    db.session.add(pending)
    db.session.flush()
    db.session.add(OrderItem(order_id=pending.id, dish_id=d1.id, name=d1.name, spec=d1.spec, price=d1.price, qty=1))
    db.session.add(OrderItem(order_id=pending.id, dish_id=d2.id, name=d2.name, spec=d2.spec, price=d2.price, qty=1))

    # 2) 待取餐 + 已打包波次
    shop2 = merchants[1]
    ready_orders = []
    for i in range(3):
        d = [x for x in dishes if x.shop_id == shop2.id][0]
        o = Order(
            order_no=gen_no("SO"),
            user_id=student.id,
            shop_id=shop2.id,
            status="ready",
            building_id=buildings[0].id,
            floor=2 + i,
            room=f"{201 + i}",
            delivery_type="room",
            goods_amount=d.price,
            delivery_fee=2,
            service_fee=round(d.price * 0.05, 2),
            total_amount=d.price + 2,
            eta_minutes=25,
            pay_no=f"MOCKREADY{i}",
            pickup_code=gen_pickup_code(),
            paid_at=now() - timedelta(minutes=10),
            accepted_at=now() - timedelta(minutes=9),
            ready_at=now() - timedelta(minutes=2),
            expect_at=now() + timedelta(minutes=15),
        )
        db.session.add(o)
        db.session.flush()
        db.session.add(OrderItem(order_id=o.id, dish_id=d.id, name=d.name, spec=d.spec, price=d.price, qty=1))
        ready_orders.append(o)

    task = DeliveryTask(
        task_no=gen_no("DT", 12),
        building_id=buildings[0].id,
        status="open",
        wave=datetime.now().strftime("%H%M"),
        order_count=len(ready_orders),
        income=round(len(ready_orders) * 2.5, 2),
        distance_km=0.6,
    )
    db.session.add(task)
    db.session.flush()
    for o in ready_orders:
        o.task_id = task.id

    # 3) 一条待处理售后
    signed = Order.query.filter_by(status="signed").first()
    if signed:
        db.session.add(
            AfterSale(
                ticket_no=gen_no("AS", 12),
                order_id=signed.id,
                type="dispute",
                reason="用户反馈餐品与订单不符，要求退款",
                user_evidence="user_photo_01.jpg",
                deadline_at=now() + timedelta(hours=2),
            )
        )

    db.session.commit()
    print("演示数据初始化完成")
    print("学生端 13600000001 / 123456")
    print("商家端 13900000000 / 123456")
    print("骑手端 13700000000 / 123456")
    print("后台   13800000000 / 123456")


if __name__ == "__main__":
    with app.app_context():
        if "--reset" in sys.argv:
            reset()
        seed()
