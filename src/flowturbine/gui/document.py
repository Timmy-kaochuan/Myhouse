"""GUI 文档模型：主窗口持有的当前工程状态（管网 + 工质 + 文件路径）。

任何修改通过 mark_dirty() 发出 changed 信号，主窗口据此刷新视图与标题。
"""

from PySide6.QtCore import QObject, Signal

from flowturbine.core.fluid import Fluid
from flowturbine.core.network import Network
from flowturbine.io import project_io


class ProjectDocument(QObject):
    """当前打开的工程；是 GUI 与核心模型的唯一桥梁。"""

    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.network = Network()
        self.fluid = Fluid("Water", 293.15)
        self.path: str | None = None
        self.dirty = False

    # ------------------------------------------------------------ 文件操作

    def new_project(self) -> None:
        """丢弃当前内容，回到空白工程。"""
        self.network = Network()
        self.fluid = Fluid("Water", 293.15)
        self.path = None
        self.dirty = False
        self.changed.emit()

    def open_project(self, path: str) -> None:
        """从 JSON 工程文件载入。失败时抛出异常且不改变当前状态。"""
        network, fluid = project_io.load_project(path)
        self.network = network
        self.fluid = fluid
        self.path = path
        self.dirty = False
        self.changed.emit()

    def save_project(self, path: str | None = None) -> None:
        """保存到 path（缺省为当前路径）。失败时抛出异常。"""
        if path is not None:
            self.path = path
        project_io.save_project(self.network, self.fluid, self.path)
        self.dirty = False
        self.changed.emit()

    # ------------------------------------------------------------ 编辑操作

    def mark_dirty(self) -> None:
        """记录一次用户修改并通知视图刷新。"""
        self.dirty = True
        self.changed.emit()
