"""应用入口：启动 FlowTurbine 桌面程序。"""

import os
import sys


def _win_taskbar_icon() -> None:
    """Windows 任务栏显示程序图标而非 Python 图标。

    以 `python -m flowturbine.app` 启动时进程是 python.exe，任务栏按
    AppUserModelID 分组会显示 Python 图标；注册独立 ID 后任务栏改用
    setWindowIcon 挂的程序图标。必须在窗口显示前调用。
    """
    if sys.platform != "win32":
        return
    try:  # noqa: S110 - 失败仅影响任务栏图标，不阻断启动
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "FlowTurbine.Application")
    except Exception:  # noqa: BLE001
        pass


def main() -> None:
    """程序主入口，初始化 Qt 应用并打开主窗口。

    环境变量 FLOWTURBINE_SMOKE=1 时启动后 300ms 自动退出并打印
    确认输出，用于打包产物与部署环境的无人值守自检。
    """
    from importlib.resources import files

    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    from flowturbine.gui.main_window import MainWindow
    from flowturbine.gui.theme import THEME_QSS

    _win_taskbar_icon()

    app = QApplication(sys.argv)
    app.setApplicationName("FlowTurbine")
    app.setOrganizationName("FlowTurbine")
    assets = files("flowturbine.gui").joinpath("assets")
    # Windows 任务栏偏好多分辨率 .ico；其他平台用 png
    icon_name = "icon.ico" if sys.platform == "win32" else "icon.png"
    app.setWindowIcon(QIcon(str(assets.joinpath(icon_name))))
    app.setStyleSheet(THEME_QSS)

    window = MainWindow()
    window.show()
    if os.environ.get("FLOWTURBINE_SMOKE"):
        from PySide6.QtCore import QTimer

        def _self_check() -> None:
            print("FLOWTURBINE_SMOKE OK")  # 供部署自检脚本断言
            app.quit()

        QTimer.singleShot(300, _self_check)
    sys.exit(app.exec())
