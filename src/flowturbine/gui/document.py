"""GUI 文档模型：主窗口持有的当前工程状态（管网 + 工质 + 文件路径）。

任何修改通过 mark_dirty() 发出 changed 信号，主窗口据此刷新视图与标题。
位置/锁定/结果档案等元数据修改用 mark_meta_dirty()：标脏但不使结果失效。
"""

import time

from PySide6.QtCore import QObject, Signal

from flowturbine.core.fluid import Fluid
from flowturbine.core.network import Network
from flowturbine.io import project_io

_HISTORY_LIMIT = 20  # 结果档案随工程保存的条数上限（超出丢弃最旧的）


class ProjectDocument(QObject):
    """当前打开的工程；是 GUI 与核心模型的唯一桥梁。"""

    # 模型内容被修改（需使旧结果失效）；new/open 也用它触发重建
    changed = Signal()
    # 仅保存完成：标题/dirty 状态更新，不得清空已有仿真结果
    saved = Signal()
    # 工程已载入且附带结果快照（主窗口据此恢复结果视图）
    results_loaded = Signal(object)
    # 布局/锁定/结果档案等元数据变化：模型未变，结果仍有效
    meta_changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.network = Network()
        self.fluid = Fluid("Water", 293.15)
        self.path: str | None = None
        self.dirty = False
        self.saved_results: dict | None = None
        # 结果档案：随工程保存的各次计算结果 [{name, time, results}]
        self.results_history: list[dict] = []

    # ------------------------------------------------------------ 文件操作

    def new_project(self) -> None:
        """丢弃当前内容，回到空白工程。"""
        self.network = Network()
        self.fluid = Fluid("Water", 293.15)
        self.path = None
        self.dirty = False
        self.saved_results = None
        self.results_history = []
        self.changed.emit()

    def open_project(self, path: str) -> dict | None:
        """从 JSON 工程载入，返回随文件保存的结果快照（无则 None）。

        失败时抛出异常且不改变当前状态。
        """
        network, fluid, snapshot, history = \
            project_io.load_project_with_results(path)
        self.network = network
        self.fluid = fluid
        self.path = path
        self.dirty = False
        self.saved_results = snapshot
        self.results_history = history
        self.changed.emit()
        if snapshot is not None:
            self.results_loaded.emit(snapshot)
        return snapshot

    def save_project(self, path: str | None = None,
                     results: dict | None = None,
                     results_history: list[dict] | None = None) -> None:
        """保存到 path（缺省当前路径）。results/results_history 为可选
        的当前结果快照与结果档案。

        保存成功只发 saved（不发 changed）：保存不是模型修改，已有
        结果和画布标注必须保留。
        """
        if path is not None:
            self.path = path
        project_io.save_project(self.network, self.fluid, self.path,
                                results=results,
                                results_history=results_history)
        self.dirty = False
        self.saved_results = results
        self.saved.emit()

    # ------------------------------------------------------------ 编辑操作

    def mark_dirty(self) -> None:
        """记录一次用户修改并通知视图刷新。"""
        self.dirty = True
        self.saved_results = None
        self.changed.emit()

    def mark_meta_dirty(self) -> None:
        """元数据修改（节点位置/锁定/结果档案）：标脏但结果仍有效。

        模型本身未变：不使 saved_results 失效，主窗口只刷新标题。
        """
        self.dirty = True
        self.meta_changed.emit()

    # ------------------------------------------------------------ 结果档案

    def add_history_entry(self, snapshot: dict) -> bool:
        """把一次求解结果存入结果档案（随工程保存，可回看/删除）。

        与已有条目完全相同的结果不重复存档；超过上限时丢弃最旧的。
        返回是否新增了条目。
        """
        if any(e["results"] == snapshot for e in self.results_history):
            return False
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        self.results_history.append(
            {"name": f"#{len(self.results_history) + 1} {now}",
             "time": now, "results": snapshot})
        if len(self.results_history) > _HISTORY_LIMIT:
            del self.results_history[:-_HISTORY_LIMIT]
        self.mark_meta_dirty()
        return True

    def delete_history_entry(self, index: int) -> None:
        """删除结果档案中的一条；索引越界时忽略。"""
        if 0 <= index < len(self.results_history):
            del self.results_history[index]
            self.mark_meta_dirty()
