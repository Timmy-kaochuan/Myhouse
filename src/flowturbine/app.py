"""应用入口：启动 FlowTurbine 桌面程序。"""

import os
import sys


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

    app = QApplication(sys.argv)
    app.setApplicationName("FlowTurbine")
    app.setOrganizationName("FlowTurbine")
    app.setWindowIcon(QIcon(str(files("flowturbine.gui").joinpath("assets/icon.png"))))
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
