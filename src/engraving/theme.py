"""Warm glass-style palette and line icons for the Windows workbench."""

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QPolygonF, QRadialGradient
from PySide6.QtWidgets import QWidget


STYLE = """
QWidget { background: #f7f5f2; color: #282c32; }
QLabel { background: transparent; }
QFrame#header {
    background: rgba(250,249,247,149);
    border: 1px solid rgba(93,91,87,61); border-top-color: rgba(255,255,255,222);
    border-radius: 13px;
}
QFrame#inspector {
    background: #f7f7f6; border: 1px solid #dededb; border-radius: 8px;
}
QFrame#status { background: #efefed; border: 1px solid #dddeda; border-radius: 6px; }
QFrame#rule { background: rgba(88,94,99,42); }
QLabel#documentName { color: #282c32; font-weight: 600; }
QLabel#section { color: #3b4149; font-weight: 600; }
QLabel#caption { color: #555a62; font-size: 12px; }
QLabel#count { color: #282c32; font-size: 20px; font-weight: 600; }
QLabel#dimensions { color: #284c69; font-size: 16px; font-weight: 600; }
QLabel#ready { color: #24674f; }
QLabel#error { color: #a2212d; }
QGraphicsView#canvas { background: #ffffff; border: 1px solid #d5d1ca; }
QScrollBar:vertical { background: #f5f2ed; width: 10px; margin: 0; }
QScrollBar:horizontal { background: #f5f2ed; height: 10px; margin: 0; }
QScrollBar::handle { background: #bdb8b0; border-radius: 4px; min-width: 24px; min-height: 24px; }
QScrollBar::handle:hover { background: #968e84; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: #f5f2ed; }
QMenuBar { background: #efefed; padding: 3px 9px; }
QMenuBar::item { border-radius: 6px; padding: 4px 10px; }
QMenu { background: #fffefa; border: 1px solid #d9d4cb; padding: 4px; }
QMenu::item { padding: 5px 26px; border-radius: 5px; }
QMenu::item:disabled, QToolButton:disabled, QPushButton:disabled { color: #79766f; }
QMenuBar::item:selected, QMenu::item:selected { background: #e7eaf0; color: #284c69; }
QToolButton, QPushButton {
    background: transparent; border: 1px solid transparent;
    border-radius: 8px; padding: 4px 9px; min-height: 23px;
}
QPushButton { background: #fbfaf8; border-color: #dbd9d4; }
QFrame#header QToolButton {
    background: transparent; border-color: transparent;
}
QFrame#header QToolButton#commandTab {
    background: rgba(255,255,255,122);
    border-color: rgba(96,103,105,55);
    font-weight: 600;
    padding-right: 19px;
}
QFrame#header QToolButton#commandTab:hover, QFrame#header QToolButton#commandTab:pressed {
    background: rgba(255,255,255,206); border-color: rgba(66,105,133,110);
}
QFrame#header QToolButton#commandTab:focus { border-color: #426985; }
QToolButton:hover, QPushButton:hover, QFrame#header QToolButton:hover {
    background: rgba(80,100,117,27);
}
QToolButton:pressed, QPushButton:pressed, QFrame#header QToolButton:pressed {
    background: rgba(80,100,117,46);
}
QFrame#header QToolButton#primary {
    background: rgba(62,101,131,28); color: #28465d;
    border-color: rgba(62,101,131,42); font-weight: 600;
}
QFrame#header QToolButton#primary:hover { background: rgba(62,101,131,52); }
QFrame#header QToolButton#primary:pressed { background: rgba(62,101,131,69); }
QLineEdit, QComboBox {
    background: #fffefa; border: 1px solid #d6d0c7;
    border-radius: 7px; padding: 5px 7px;
    selection-background-color: #456983; selection-color: #ffffff;
}
QToolButton:focus, QPushButton:focus, QLineEdit:focus, QComboBox:focus,
QFrame#header QToolButton:focus,
QFrame#header QToolButton#primary:focus { border-color: #426985; }
QToolTip { background: #fffefa; color: #282c32; border: 1px solid #d6d0c7; padding: 4px; }
"""


class WorkbenchBackdrop(QWidget):
    """Paint one shared, soft background underneath the translucent controls."""

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(event.rect(), QColor("#eeefed"))
        width, height = self.width(), self.height()
        # Broad, desaturated light pools have no identifiable linework to bleed under labels.
        for x, y, radius, color in (
            (width * 0.05, height * 0.67, min(420, height * 0.65), "#9baeb3"),
            (width * 0.19, height * 0.08, min(520, width * 0.53), "#c2b2a2"),
            (width * 0.85, height * 0.03, min(420, width * 0.4), "#a5b6c4"),
        ):
            tint = QColor(color)
            tint.setAlpha(165)
            light = QRadialGradient(QPointF(x, y), radius)
            light.setColorAt(0.0, tint)
            tint.setAlpha(68)
            light.setColorAt(0.58, tint)
            tint.setAlpha(0)
            light.setColorAt(1.0, tint)
            painter.fillRect(event.rect(), light)
        painter.end()


_ICON_STROKES = {
    "open": (((2, 12), (2, 4), (6, 4), (8, 6), (14, 6), (14, 12), (2, 12)),),
    "save": (((3, 2), (11, 2), (14, 5), (14, 14), (3, 14), (3, 2)),
             ((5, 14), (5, 9), (12, 9), (12, 14)), ((6, 2), (6, 6), (10, 6), (10, 2))),
    "undo": (((6, 3), (2, 7), (6, 11)), ((2, 7), (10, 7), (13, 8), (14, 11))),
    "redo": (((10, 3), (14, 7), (10, 11)), ((14, 7), (6, 7), (3, 8), (2, 11))),
    "import": (((2, 10), (2, 14), (14, 14), (14, 10)),
               ((8, 2), (8, 11)), ((5, 8), (8, 11), (11, 8))),
    "export": (((2, 10), (2, 14), (14, 14), (14, 10)),
               ((8, 11), (8, 2)), ((5, 5), (8, 2), (11, 5))),
}


def toolbar_icon(name: str) -> QIcon:
    pixmap = QPixmap(32, 32)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor("#385873"), 1.3, Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    for vertices in _ICON_STROKES[name]:
        painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in vertices]))
    painter.end()
    return QIcon(pixmap)
