import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def _load_env():
    env_file = BASE_DIR / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


_load_env()


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "campus-food-dev-secret-key")
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "DATABASE_URL",
        "mysql+pymysql://root:123456@127.0.0.1:3306/campus_food?charset=utf8mb4",
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True, "pool_recycle": 280, "pool_size": 10, "max_overflow": 20}

    # 数据加密密钥（学号、手机号），生产环境必须通过环境变量注入
    FIELD_KEY = os.environ.get("FIELD_KEY", "I7LyK6FaZ7btyqxwGmhrtLjfZbVRA9e9mEP1ByVv1RU=")

    SESSION_COOKIE_NAME = "campus_food_session"
    PERMANENT_SESSION_LIFETIME = 60 * 60 * 12

    # 业务参数（可在后台调度配置中覆盖）
    ACCEPT_WARN_MINUTES = 3
    ACCEPT_CANCEL_MINUTES = 5
    SLOT_MINUTES = 10
    TASK_MAX_ORDERS = 5
    NO_RIDER_WARN_MINUTES = 8
    LATE_NOTICE_MINUTES = 10

    TIMEZONE = "Asia/Shanghai"


class DevConfig(Config):
    DEBUG = True
