"""Workspace Qt adapter: presentation only, with no command dispatch or project mutation."""

from pathlib import Path

from PySide6.QtCore import QAbstractListModel, QModelIndex, QObject, QSignalBlocker, QStandardPaths, QTimer, Qt, Signal
from PySide6.QtWidgets import QApplication, QDockWidget

from .document import CamOperation, ReliefOperation
from .workspace_layout import Layout, PAGES, fit_to_screens, read_layout, write_layout

LEFT, RIGHT = Qt.DockWidgetArea.LeftDockWidgetArea, Qt.DockWidgetArea.RightDockWidgetArea


def user_layout_path():
    root = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)
    return Path(root) / "workspace-layout.json" if root else None


class InspectorDock(QDockWidget):
    user_closed = Signal()

    def closeEvent(self, event):
        super().closeEvent(event)
        if event.isAccepted():
            self.user_closed.emit()


class LayerRowsModel(QAbstractListModel):
    """Stable, read-only layer rows; the existing guarded layer form owns writes."""

    def __init__(self, parent):
        super().__init__(parent)
        self.rows = ()
        self.stamp = None
        self.active_name = ""

    def set_rows(self, rows, stamp, active):
        if stamp != self.stamp or rows != self.rows:
            self.beginResetModel()
            self.rows, self.stamp, self.active_name = rows, stamp, active
            self.endResetModel()
        else:
            self.set_active(active)

    def set_active(self, active):
        if active != self.active_name:
            self.active_name = active
            if self.rows:
                self.dataChanged.emit(self.index(0, 0), self.index(len(self.rows)-1, 0),
                                      [int(Qt.ItemDataRole.DisplayRole), int(Qt.ItemDataRole.ToolTipRole)])

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def row_at(self, index, stamp):
        if (stamp != self.stamp or not index.isValid() or index.model() is not self
                or not 0 <= index.row() < len(self.rows)):
            return None
        return self.rows[index.row()]

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        row = self.row_at(index, self.stamp)
        if row is None:
            return None
        states = ["隐藏" if row.off else "未关闭", "冻结" if row.frozen else "未冻结",
                  "锁定" if row.locked else "未锁定"]
        if row.name == self.active_name:
            states.insert(0, "当前绘制层")
        status = " · ".join(states)
        if role == Qt.ItemDataRole.DisplayRole:
            # State before name, so a long name cannot hide the important flags.
            return f"{status} · {row.count} 件\n{row.name}"
        if role == Qt.ItemDataRole.ToolTipRole:
            from html import escape
            return "<qt>" + escape(f"{row.name} | {status} | ACI {row.color} | {row.count} 个对象") + "</qt>"
        if role == Qt.ItemDataRole.UserRole:
            return row.name
        return None


class StoredOperations(QAbstractListModel):
    """Lazy, read-only saved order. No selection of entities or operation recalculation."""

    def __init__(self, parent):
        super().__init__(parent)
        self.rows = ()

    def set_rows(self, rows):
        if rows is not self.rows:
            self.beginResetModel()
            self.rows = rows
            self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self.rows):
            return None
        op = self.rows[index.row()]
        if role == Qt.ItemDataRole.ToolTipRole:
            return op.id
        if role == Qt.ItemDataRole.DisplayRole:
            kind = ("二维" if isinstance(op, CamOperation) else
                    "浮雕" if isinstance(op, ReliefOperation) else "工序")
            return f"{index.row() + 1}. {kind} · {'已启用' if op.enabled else '已停用'} · {op.id}"
        return None


def _screens():
    primary = QApplication.primaryScreen()
    ordered = ([primary] if primary else []) + [s for s in QApplication.screens() if s != primary]
    return tuple(s.availableGeometry().getRect() for s in ordered if not s.availableGeometry().isEmpty())


def _rehome(widget, rect, screens):
    if not screens:
        return
    # Retain the native frame, including the draggable title bar, on one real display.
    client, frame = widget.geometry(), widget.frameGeometry()
    l, t = max(0, client.left()-frame.left()), max(0, client.top()-frame.top())
    r, b = max(0, frame.right()-client.right()), max(0, frame.bottom()-client.bottom())
    x, y, w, h = rect
    fx, fy, fw, fh = fit_to_screens((x-l, y-t, w+l+r, h+t+b), screens)
    target = (fx+l, fy+t, max(1, fw-l-r), max(1, fh-t-b))
    if client.getRect() != target:
        widget.setGeometry(*target)


class WorkspaceLayout(QObject):
    def __init__(self, window, path):
        super().__init__(window)
        self.window, self.path = window, path
        self.loaded = read_layout(path)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.recover)
        app = QApplication.instance()
        for screen in app.screens():
            self.watch_screen(screen)
        app.screenAdded.connect(self.screen_added)
        app.screenRemoved.connect(self.schedule_recovery)
        app.primaryScreenChanged.connect(self.schedule_recovery)

    def watch_screen(self, screen):
        screen.availableGeometryChanged.connect(self.schedule_recovery)
        screen.geometryChanged.connect(self.schedule_recovery)

    def screen_added(self, screen):
        self.watch_screen(screen)
        self.schedule_recovery()

    def schedule_recovery(self, *_):
        self.timer.start(0)  # inspect final topology after Qt completes the change

    def recover(self):
        w, screens = self.window, _screens()
        if not screens:
            return
        if not (w.isMaximized() or w.isFullScreen() or w.isMinimized()):
            _rehome(w, w.geometry().getRect(), screens)
        elif w.isVisible() and w.isMaximized() and w.windowHandle():
            if not any(s.availableGeometry().contains(w.frameGeometry().center()) for s in QApplication.screens()):
                w.windowHandle().setScreen(QApplication.primaryScreen())
                w.showNormal()
                _rehome(w, w.geometry().getRect(), screens)
                w.showMaximized()
        for dock in (w.inspector_dock, w.trace_dock, w._cam_dock):
            if dock is not None and dock.isFloating():
                _rehome(dock, dock.geometry().getRect(), screens)

    def apply(self, layout, *, startup=False):
        w, screens = self.window, _screens()
        w._inspector_preference = {"auto": None, "shown": True, "hidden": False}[layout.visibility]
        dock = w.inspector_dock
        side = LEFT if layout.side == "left" else RIGHT
        if dock.isFloating():
            dock.setFloating(False)
        if w.dockWidgetArea(dock) != side:
            w.addDockWidget(side, dock)
        trace_side = LEFT if layout.trace_side == "left" else RIGHT
        if w.trace_dock.isHidden() and not w.trace_dock.isFloating() and w.dockWidgetArea(w.trace_dock) != trace_side:
            with QSignalBlocker(w.trace_dock):
                w.addDockWidget(trace_side, w.trace_dock)
                w.trace_dock.hide()  # moving a closed transient dock must never enter tracing
        if layout.window:
            _rehome(w, layout.window, screens)
        if layout.floating:
            dock.setFloating(True)
            _rehome(dock, layout.floating, screens)
        else:
            w.resizeDocks([dock], [min(layout.dock_width, max(195, w.width() // 2))], Qt.Orientation.Horizontal)
        w.workspace_tabs.setCurrentIndex(PAGES.index(layout.page))
        w._sync_inspector()
        if startup and layout.maximized:
            w.setWindowState(w.windowState() | Qt.WindowState.WindowMaximized)
        if self.path is not None or not startup:
            self.schedule_recovery()

    def load(self):
        self.apply(self.loaded.layout, startup=True)
        if self.loaded.status in {"newer", "oversized", "unreadable"}:
            self.window.status.setText("已用默认布局；原布局无法安全读取，本次不覆盖。")
        elif self.loaded.status == "invalid":
            self.window.status.setText("布局配置损坏；已用默认布局，正常退出时可保存。")

    def capture(self):
        w, dock = self.window, self.window.inspector_dock
        rect = w.normalGeometry() if w.isMaximized() or w.isMinimized() or w.isFullScreen() else w.geometry()
        return Layout(window=rect.getRect() if rect.isValid() else None, maximized=w.isMaximized(),
                      visibility={None: "auto", True: "shown", False: "hidden"}[w._inspector_preference],
                      page=PAGES[w.workspace_tabs.currentIndex()], side="left" if w.dockWidgetArea(dock) == LEFT else "right",
                      floating=dock.geometry().getRect() if dock.isFloating() else None,
                      dock_width=max(1, dock.width()), trace_side="left" if w.dockWidgetArea(w.trace_dock) == LEFT else "right")

    def save(self):
        if self.path is None or not self.loaded.writable:
            return False
        return write_layout(self.path, self.capture())
