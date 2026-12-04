"""应用入口：启动 FlowTurbine 桌面程序。"""

import sys


def main() -> None:
    """程序主入口，初始化 Qt 应用并打开主窗口。"""
    from PySide6.QtWidgets import QApplication

    from flowturbine.gui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("FlowTurbine")
    app.setOrganizationName("FlowTurbine")

    window = MainWindow()
    window.show()
    sys.exit(app.exec())
