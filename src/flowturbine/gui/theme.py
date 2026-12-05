"""浅色专业主题：全局 QSS 样式表。

设计基调：白底卡片 + 浅灰窗口底 + 蓝色强调色（工程软件惯例），
画布底色与面板区隔，元件符号配色见 topology_canvas._TYPE_COLORS。
"""

THEME_QSS = """
/* ------------------------------------------------ 基础 */
QMainWindow, QDialog {
    background: #F3F4F6;
}
QToolTip {
    background: #1F2937;
    color: #F9FAFB;
    border: none;
    padding: 4px 8px;
    border-radius: 4px;
}

/* ------------------------------------------------ 菜单栏/菜单 */
QMenuBar {
    background: #FFFFFF;
    border-bottom: 1px solid #E5E7EB;
    padding: 2px 6px;
}
QMenuBar::item {
    background: transparent;
    padding: 5px 10px;
    border-radius: 4px;
    color: #1F2937;
}
QMenuBar::item:selected { background: #EFF6FF; color: #1D4ED8; }
QMenu {
    background: #FFFFFF;
    border: 1px solid #D1D5DB;
    border-radius: 6px;
    padding: 5px;
}
QMenu::item {
    padding: 6px 28px 6px 14px;
    border-radius: 4px;
    color: #1F2937;
}
QMenu::item:selected { background: #2563EB; color: #FFFFFF; }
QMenu::item:disabled { color: #9CA3AF; }
QMenu::separator {
    height: 1px;
    background: #E5E7EB;
    margin: 4px 8px;
}

/* ------------------------------------------------ 树/表 */
QTreeWidget {
    background: #FFFFFF;
    border: 1px solid #E5E7EB;
    border-radius: 6px;
    padding: 2px;
}
QTreeWidget::item:selected { background: #DBEAFE; color: #1E3A8A; }
QTreeWidget::branch { background: #FFFFFF; }

QTableWidget {
    background: #FFFFFF;
    border: none;
    gridline-color: #F0F1F3;
    alternate-background-color: #FAFBFC;
    selection-background-color: #DBEAFE;
    selection-color: #1E3A8A;
}
QHeaderView::section {
    background: #F3F4F6;
    color: #4B5563;
    border: none;
    border-bottom: 1px solid #D1D5DB;
    padding: 5px 8px;
    font-weight: 600;
}

/* ------------------------------------------------ 选项卡 */
QTabWidget::pane {
    border: 1px solid #E5E7EB;
    border-radius: 0 6px 6px 6px;
    background: #FFFFFF;
    top: -1px;
}
QTabBar::tab {
    background: transparent;
    color: #6B7280;
    padding: 6px 14px;
    border: none;
    border-bottom: 2px solid transparent;
    margin-right: 2px;
}
QTabBar::tab:hover { color: #1F2937; }
QTabBar::tab:selected {
    color: #1D4ED8;
    border-bottom: 2px solid #2563EB;
}

/* ------------------------------------------------ 分组框（卡片） */
QGroupBox {
    background: #FFFFFF;
    border: 1px solid #E5E7EB;
    border-radius: 8px;
    margin-top: 12px;
    padding: 10px 10px 8px 10px;
    font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
    color: #1F2937;
}
QScrollArea { background: transparent; border: none; }
QScrollArea > QWidget > QWidget { background: transparent; }

/* ------------------------------------------------ 输入控件 */
QLineEdit, QDoubleSpinBox, QSpinBox, QComboBox {
    background: #FFFFFF;
    border: 1px solid #C4CAD3;
    border-radius: 5px;
    padding: 4px 6px;
    color: #1F2937;
    selection-background-color: #2563EB;
}
QLineEdit:focus, QDoubleSpinBox:focus, QSpinBox:focus, QComboBox:focus {
    border: 1px solid #2563EB;
}
QLineEdit:disabled, QDoubleSpinBox:disabled {
    background: #F3F4F6;
    color: #9CA3AF;
}
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button,
QSpinBox::up-button, QSpinBox::down-button {
    background: transparent;
    border: none;
    width: 14px;
}
QComboBox::drop-down { border: none; width: 18px; }

QPushButton {
    background: #FFFFFF;
    border: 1px solid #C4CAD3;
    border-radius: 5px;
    padding: 5px 14px;
    color: #1F2937;
}
QPushButton:hover {
    background: #EFF6FF;
    border: 1px solid #2563EB;
    color: #1D4ED8;
}
QPushButton:pressed { background: #DBEAFE; }
QPushButton:default {
    background: #2563EB;
    border: 1px solid #2563EB;
    color: #FFFFFF;
}
QPushButton:default:hover { background: #1D4ED8; }

QCheckBox { spacing: 6px; color: #1F2937; }
QCheckBox::indicator {
    width: 15px;
    height: 15px;
    border: 1px solid #C4CAD3;
    border-radius: 3px;
    background: #FFFFFF;
}
QCheckBox::indicator:hover { border: 1px solid #2563EB; }
QCheckBox::indicator:checked {
    background: #2563EB;
    border: 1px solid #2563EB;
}

/* ------------------------------------------------ 布局件 */
QSplitter::handle { background: transparent; }
QSplitter::handle:horizontal { width: 5px; }
QSplitter::handle:vertical { height: 5px; }
QSplitter::handle:hover { background: #DBEAFE; }

QStatusBar {
    background: #EEF0F3;
    border-top: 1px solid #E5E7EB;
    color: #4B5563;
}

/* ------------------------------------------------ 工具栏/停靠窗 */
QToolBar {
    background: #FFFFFF;
    border-bottom: 1px solid #E5E7EB;
    padding: 3px 8px;
    spacing: 3px;
}
QToolBar::separator {
    width: 1px;
    background: #E5E7EB;
    margin: 4px 6px;
}
QToolButton {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 5px;
    padding: 4px 10px;
    color: #1F2937;
}
QToolButton:hover { background: #EFF6FF; color: #1D4ED8; }
QToolButton:pressed, QToolButton:checked {
    background: #DBEAFE;
    color: #1E3A8A;
}

QDockWidget {
    font-weight: 600;
    color: #1F2937;
}
QDockWidget::title {
    background: #EEF0F3;
    padding: 5px 10px;
    border-bottom: 1px solid #E5E7EB;
}

/* ------------------------------------------------ 画布 */
QGraphicsView { background: #F7F9FB; border: none; }

/* ------------------------------------------------ 滚动条 */
QScrollBar:vertical {
    background: transparent;
    width: 10px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    background: #C7CDD6;
    border-radius: 4px;
    min-height: 30px;
}
QScrollBar::handle:vertical:hover { background: #9AA3AE; }
QScrollBar:horizontal {
    background: transparent;
    height: 10px;
    margin: 2px;
}
QScrollBar::handle:horizontal {
    background: #C7CDD6;
    border-radius: 4px;
    min-width: 30px;
}
QScrollBar::handle:horizontal:hover { background: #9AA3AE; }
QScrollBar::add-line, QScrollBar::sub-line {
    width: 0;
    height: 0;
}
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
"""
