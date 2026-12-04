"""FlowTurbine 主窗口。"""

from PySide6.QtWidgets import QMainWindow


class MainWindow(QMainWindow):
    """主窗口：工程管理、管网建模、仿真运行与结果查看。"""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("FlowTurbine")
        self.resize(1200, 800)
        # TODO: 菜单栏/工具栏、管网图形编辑区、属性面板、结果视图
