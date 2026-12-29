"""Desktop-only key ownership and locating the existing A-101 entry, without dispatch."""

import weakref

from PySide6.QtCore import QEvent, QObject, QPoint, Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView, QAbstractSpinBox, QApplication, QComboBox, QDialog,
    QLineEdit, QMenu, QPlainTextEdit, QTextEdit, QToolButton, QWidget,
)

from .command_catalog import shortcut_bindings, shortcut_conflict


def _ancestors(widget):
    while isinstance(widget, QWidget):
        yield widget
        widget = widget.parentWidget()


def modal_blocks(window):
    modal = QApplication.activeModalWidget()
    if modal is None or not modal.isVisible():
        return False
    if modal.windowModality() == Qt.WindowModality.ApplicationModal or modal.parentWidget() is None:
        return True
    return window in tuple(_ancestors(modal))


_modal_blocks = modal_blocks


_APP_FILTER_NAME = "_workbenchAppShortcutFilter"
_APP_FILTERS: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def _app_shortcut_filter(app):
    flt = _APP_FILTERS.get(app)
    if flt is None:
        flt = app.findChild(_AppShortcutFilter, _APP_FILTER_NAME)
        if flt is None:
            flt = _AppShortcutFilter(app)
            app.installEventFilter(flt)
        try:
            _APP_FILTERS[app] = flt
        except TypeError:
            pass
    return flt


class _AppShortcutFilter(QObject):
    """Single QApplication-level shortcut dispatcher shared by all WorkbenchWindows."""

    def __init__(self, app):
        super().__init__(app)
        self.setObjectName(_APP_FILTER_NAME)
        self._guards: dict[object, ShortcutGuard] = {}

    def register(self, guard):
        window = guard.window
        self._guards[window] = guard
        key_ref = weakref.ref(window)
        guard_ref = weakref.ref(guard)

        def _cleanup(*_):
            w = key_ref()
            if w is not None and self._guards.get(w) is guard_ref():
                self._guards.pop(w, None)
            else:
                self._guards = {k: v for k, v in self._guards.items() if v is not guard_ref()}

        window.destroyed.connect(_cleanup)

    def unregister(self, window):
        self._guards.pop(window, None)

    def eventFilter(self, receiver, event):
        kind = event.type()
        if kind != QEvent.Type.ShortcutOverride and kind != QEvent.Type.Shortcut:
            return False
        if kind == QEvent.Type.Shortcut:
            if isinstance(receiver, QAction):
                guard = self._guards.get(receiver.parent())
                if guard is not None:
                    return guard.handle_shortcut(receiver, event)
            return False
        # ShortcutOverride: walk receiver ancestors to locate owning registered window.
        for widget in _ancestors(receiver):
            guard = self._guards.get(widget)
            if guard is not None:
                return guard.handle_override(receiver, event)
        return False


class ShortcutGuard(QObject):
    """Reserve editor/dialog keys without consuming their actual KeyPress or IME events."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        app = QApplication.instance()
        if app is not None:
            _app_shortcut_filter(app).register(self)

    def _protected(self, widget):
        chain = tuple(_ancestors(widget))
        if self.window.canvas in chain:
            return False
        # A floating dock is a Qt window even though owned by this workbench.
        return any(
            isinstance(w, (QLineEdit, QPlainTextEdit, QTextEdit, QAbstractSpinBox,
                           QComboBox, QAbstractItemView, QMenu, QDialog))
            or w.testAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled)
            or (w is not self.window and w.isWindow())
            for w in chain if w is not self.window
        )

    def _blocked(self):
        if QApplication.activePopupWidget() is not None or modal_blocks(self.window):
            return True
        focus = QApplication.focusWidget()
        if focus is None:
            active = QApplication.activeWindow()
            return active is not None and active is not self.window
        return self.window not in tuple(_ancestors(focus)) or self._protected(focus)

    def handle_override(self, receiver, event):
        if self.window not in tuple(_ancestors(receiver)) or not self._protected(receiver):
            return False
        key = QKeySequence(event.keyCombination()).toString(QKeySequence.SequenceFormat.PortableText)
        if key in shortcut_bindings(self.window):
            # The real key press still goes to the edit, dialog or menu. Even
            # while composing Chinese text, it cannot invoke the CAD QAction.
            event.accept()
            return True
        return False

    def handle_shortcut(self, receiver, event):
        if receiver.parent() is not self.window or receiver not in self.window.actions():
            return False
        if not receiver.isEnabled() or self._blocked():
            return True
        key = event.key().toString(QKeySequence.SequenceFormat.PortableText)
        owners = shortcut_bindings(self.window).get(key, ())
        if event.isAmbiguous() or len(owners) > 1:
            detail = shortcut_conflict(self.window, key, owners)
            self.window.status.setText(f"快捷键冲突：{detail}。请使用明确的菜单入口。")
            return True
        return False

    def eventFilter(self, receiver, event):
        kind = event.type()
        if kind == QEvent.Type.ShortcutOverride:
            return self.handle_override(receiver, event)
        elif kind == QEvent.Type.Shortcut and isinstance(receiver, QAction):
            return self.handle_shortcut(receiver, event)
        return False


def _menu_with_action(menu, target):
    if target in menu.actions():
        return menu
    for action in menu.actions():
        child = action.menu()
        if child is not None:
            found = _menu_with_action(child, target)
            if found is not None:
                return found
    return None


def entry_location(window, entry_id, source):
    """Resolve current live QAction identity; no snapshot objects are executable."""
    hits = [a for a in window.actions() if a.property("catalogEntryId") == entry_id]
    if len(hits) != 1:
        return None
    target = hits[0]
    if source == "menu":
        bar = window.menuBar()
        for action in bar.actions():
            if action.menu() is not None:
                menu = _menu_with_action(action.menu(), target)
                if menu is not None and action.isVisible() and target.isVisible():
                    pos = bar.actionGeometry(action).bottomLeft()
                    return target, menu, bar.mapToGlobal(pos)
    elif source == "toolbar":
        for button in window.findChildren(QToolButton):
            if not button.isVisible() or not target.isVisible():
                continue
            if button.defaultAction() is target:
                return target, button, None
            if button.objectName() == "commandTab" and button.menu() is not None:
                menu = _menu_with_action(button.menu(), target)
                if menu is not None:
                    return target, menu, button.mapToGlobal(QPoint(0, button.height()))
    return None


def locate_entry(window, entry_id, source):
    """Only open/select the real menu entry or focus its toolbar button."""
    location = entry_location(window, entry_id, source)
    if location is None or _modal_blocks(window):
        return False
    target, control, pos = location
    window.activateWindow()
    if isinstance(control, QMenu):
        control.popup(pos)
        control.setActiveAction(target)
    else:
        control.setFocus(Qt.FocusReason.OtherFocusReason)
    return True
