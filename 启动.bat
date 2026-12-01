@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================
echo   校园食刻 · 校园外卖平台
echo   学生端 13600000001  商家端 13900000000
echo   骑手端 13700000000  后台   13800000000
echo   演示账号密码统一 123456
echo   启动成功后窗口会打印实际访问地址
echo ============================================

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" run.py
) else (
    python run.py
)
pause
