"""评价服务：一单一评、商家回复、评分聚合。

PRD R09「评价与商家评分」的落点：
- 只有已签收订单可评价，且一笔订单只能评一次（order_id 唯一索引兜底）
- 评分聚合只统计未被运营隐藏的评价
"""
from sqlalchemy import func

from ..models import REVIEW_TAGS, Review, db, now
from ..utils import BizError, log_action, notify

MAX_CONTENT = 200
MAX_TAGS = 4


def review_of_order(order):
    return Review.query.filter_by(order_id=order.id).first()


def create_review(user, order, rating, tags=None, content=None, images=None):
    if order.user_id != user.id:
        raise BizError("这笔订单不属于当前账号")
    if order.status != "signed":
        raise BizError("订单签收后才能评价")
    if review_of_order(order):
        raise BizError("这笔订单已经评价过了")

    try:
        rating = int(rating)
    except (TypeError, ValueError):
        raise BizError("请先选择评分")
    if rating < 1 or rating > 5:
        raise BizError("评分需在 1—5 星之间")

    text = (content or "").strip()
    if len(text) > MAX_CONTENT:
        raise BizError(f"评价内容最多 {MAX_CONTENT} 字")

    picked = [t for t in (tags or []) if t in REVIEW_TAGS][:MAX_TAGS]

    review = Review(
        order_id=order.id,
        user_id=user.id,
        shop_id=order.shop_id,
        rider_id=order.rider_id,
        rating=rating,
        tags=",".join(picked),
        content=text,
        images=(images or "").strip()[:255],
    )
    db.session.add(review)
    log_action("提交评价", order.order_no, f"{rating} 星{'、' + ','.join(picked) if picked else ''}")
    notify(
        order.shop.owner_id,
        "收到新评价",
        f"{order.order_no} 获得 {rating} 星评价，可在「评价」页回复",
        "info" if rating >= 4 else "warn",
    )
    db.session.commit()
    return review


def reply_review(review, text, actor=None):
    text = (text or "").strip()
    if not text:
        raise BizError("回复内容不能为空")
    if len(text) > MAX_CONTENT:
        raise BizError(f"回复最多 {MAX_CONTENT} 字")
    review.reply = text
    review.replied_at = now()
    log_action("回复评价", f"RV{review.id}", text[:40], actor=actor)
    db.session.commit()
    return review


def hide_review(review, hidden=True):
    review.hidden = bool(hidden)
    log_action("隐藏评价" if hidden else "恢复评价", f"RV{review.id}", f"{review.rating} 星")
    db.session.commit()
    return review


def rating_map(shop_ids=None):
    """{shop_id: (平均分, 评价数)}，只统计未隐藏评价。"""
    query = db.session.query(
        Review.shop_id, func.avg(Review.rating), func.count(Review.id)
    ).filter(Review.hidden.is_(False))
    if shop_ids is not None:
        query = query.filter(Review.shop_id.in_(list(shop_ids)))
    rows = query.group_by(Review.shop_id).all()
    return {sid: (round(float(avg), 1), int(cnt)) for sid, avg, cnt in rows}


def shop_rating(shop_id):
    return rating_map([shop_id]).get(shop_id, (None, 0))


def recent_reviews(shop_id, limit=3):
    return (
        Review.query.filter_by(shop_id=shop_id, hidden=False)
        .order_by(Review.id.desc())
        .limit(limit)
        .all()
    )


def star_distribution(shop_id):
    """商家端评级分布：{5: n, 4: n, ...}"""
    rows = (
        db.session.query(Review.rating, func.count(Review.id))
        .filter(Review.shop_id == shop_id, Review.hidden.is_(False))
        .group_by(Review.rating)
        .all()
    )
    dist = {star: 0 for star in range(1, 6)}
    for rating, count in rows:
        dist[int(rating)] = int(count)
    return dist
