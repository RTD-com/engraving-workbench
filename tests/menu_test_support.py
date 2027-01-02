"""Locate leaves of real Qt menus; mouse tests traverse each displayed level."""

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication


def entries(menu):
    for action in menu.actions():
        if action.isSeparator():
            continue
        if action.menu() is None:
            yield (action,)
        else:
            for tail in entries(action.menu()):
                yield (action, *tail)


def path_to(window, label_or_id):
    matches = [path for path in entries(window.menuBar()) if label_or_id in
               (path[-1].text(), path[-1].property("catalogEntryId"))]
    assert len(matches) == 1, (label_or_id, len(matches))
    return matches[0]


def leaf(window, label_or_id):
    return path_to(window, label_or_id)[-1]


def mouse_menu(window, label_or_id):
    bar = window.menuBar()
    top, *groups, target = path_to(window, label_or_id)
    QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.actionGeometry(top).center())
    QApplication.processEvents()
    menu = top.menu()
    assert menu.isVisible(), top.text()
    for entry in groups:
        pos = menu.actionGeometry(entry).center()
        QApplication.sendEvent(menu, QMouseEvent(
            QEvent.Type.MouseMove, QPointF(pos), QPointF(menu.mapToGlobal(pos)),
            Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
        menu = entry.menu()
        for _ in range(60):
            if menu.isVisible():
                break
            QTest.qWait(20)
        assert menu.isVisible(), entry.text()
    assert target.isEnabled() and target.isVisible(), target.text()
    QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(target).center())
    QApplication.processEvents()
