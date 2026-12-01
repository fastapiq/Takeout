import os
import socket

from app import create_app
from app.models import db

app = create_app()


def pick_port(preferred: int, span: int = 20) -> int:
    """从 preferred 开始挑一个真正能绑定的端口，避免端口被占用导致启动直接失败。"""
    for port in range(preferred, preferred + span):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("0.0.0.0", port))
            s.close()
            return port
        except OSError:
            s.close()
            continue
    raise SystemExit(f"{preferred}-{preferred + span - 1} 端口全部被占用，请先释放端口")


if __name__ == "__main__":
    with app.app_context():
        db.create_all()

    want = int(os.environ.get("PORT", 5000))
    # 默认单进程运行：开着 reloader 时子进程会重新选端口，导致窗口打印的地址和实际监听不一致
    use_reloader = os.environ.get("RELOAD") == "1"
    port = pick_port(want)
    base = f"http://127.0.0.1:{port}"

    print("=" * 60)
    if port != want:
        print(f"提示：{want} 端口被占用，已自动改用 {port}")
    print(f"服务已启动：{base}")
    print(f"  学生端 {base}/student/   商家端 {base}/merchant/")
    print(f"  骑手端 {base}/rider/     后台   {base}/admin/")
    print("演示账号密码统一 123456，Ctrl+C 停止服务")
    if not use_reloader:
        print("（改完代码需手动重启；需要热重载请设置环境变量 RELOAD=1）")
    print("=" * 60)

    app.run(host="0.0.0.0", port=port, debug=True, use_reloader=use_reloader)
