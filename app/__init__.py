import os

from flask import Flask, jsonify, render_template, request

from config import Config
from .models import db
from .utils import BizError, register_template_helpers


def create_app(config_class=Config):
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config.from_object(config_class)

    db.init_app(app)
    register_template_helpers(app)

    from .blueprints.auth import bp as auth_bp
    from .blueprints.student import bp as student_bp
    from .blueprints.merchant import bp as merchant_bp
    from .blueprints.rider import bp as rider_bp
    from .blueprints.admin import bp as admin_bp
    from .blueprints.api import bp as api_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(student_bp)
    app.register_blueprint(merchant_bp, url_prefix="/merchant")
    app.register_blueprint(rider_bp, url_prefix="/rider")
    app.register_blueprint(admin_bp, url_prefix="/admin")
    app.register_blueprint(api_bp, url_prefix="/api")

    @app.route("/")
    def index():
        return render_template("landing.html")

    @app.errorhandler(BizError)
    def handle_biz_error(err):
        if request.path.startswith("/api/"):
            return jsonify({"code": err.code, "message": err.message}), err.code
        return render_template("error.html", message=err.message, code=err.code), err.code

    @app.errorhandler(404)
    def not_found(err):
        if request.path.startswith("/api/"):
            return jsonify({"code": 404, "message": "接口不存在"}), 404
        return render_template("error.html", message="页面不存在", code=404), 404

    @app.errorhandler(500)
    def server_error(err):
        if request.path.startswith("/api/"):
            return jsonify({"code": 500, "message": "服务异常，请稍后重试"}), 500
        return render_template("error.html", message="服务异常，请稍后重试", code=500), 500

    if os.environ.get("WERKZEUG_RUN_MAIN") == "true" or not app.debug:
        from .jobs import init_scheduler

        init_scheduler(app)

    return app
