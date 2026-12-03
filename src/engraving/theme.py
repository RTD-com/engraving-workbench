"""Light palette and line icons for the Windows workbench."""

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QPolygonF


STYLE = """
QWidget { background: #f7f8fa; color: #1e2733; }
QLabel { background: transparent; }
QFrame#header, QFrame#tools, QFrame#inspector, QFrame#status { background: #f7f8fa; }
QFrame#header, QMenuBar { border-bottom: 1px solid #dce1e8; }
QFrame#tools { border-right: 1px solid #dce1e8; }
QFrame#inspector { border-left: 1px solid #dce1e8; }
QFrame#status { border-top: 1px solid #dce1e8; }
QFrame#rule { background: #dce1e8; }
QLabel#documentName { color: #1e2733; font-weight: 600; }
QLabel#section { color: #344153; font-weight: 600; }
QLabel#caption { color: #596579; font-size: 12px; }
QLabel#count { color: #1e2733; font-size: 20px; font-weight: 600; }
QLabel#dimensions { color: #1d477a; font-size: 16px; font-weight: 600; }
QLabel#ready { color: #24674f; }
QLabel#error { color: #a2212d; }
QGraphicsView#canvas { background: #ffffff; border: none; }
QScrollBar:vertical { background: #f7f8fa; width: 10px; margin: 0; }
QScrollBar:horizontal { background: #f7f8fa; height: 10px; margin: 0; }
QScrollBar::handle { background: #bdc6d2; border-radius: 4px; min-width: 24px; min-height: 24px; }
QScrollBar::handle:hover { background: #8d9bb0; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: #f7f8fa; }
QMenuBar { padding: 3px 7px; }
QMenuBar::item { border-radius: 5px; padding: 4px 10px; }
QMenu { background: #ffffff; border: 1px solid #d4dce6; padding: 4px; }
QMenu::item { padding: 5px 26px; border-radius: 4px; }
QMenu::item:disabled, QToolButton:disabled, QPushButton:disabled { color: #748092; }
QMenuBar::item:selected, QMenu::item:selected { background: #e5edf8; color: #153c70; }
QToolButton, QPushButton {
    background: transparent; border: 1px solid transparent;
    border-radius: 6px; padding: 4px 9px; min-height: 23px;
}
QFrame#tools QToolButton { text-align: left; padding: 4px 12px; }
QPushButton { background: #ffffff; border-color: #cbd5e1; }
QToolButton:hover, QPushButton:hover { background: #e9eff7; }
QToolButton:pressed, QPushButton:pressed { background: #dce8f7; }
QToolButton:focus, QPushButton:focus, QLineEdit:focus, QComboBox:focus {
    border: 1px solid #2361b0;
}
QToolButton#primary {
    background: #dfecfd; color: #154681; border-color: #cbdff9; font-weight: 600;
}
QToolButton#primary:hover { background: #d1e4fc; }
QToolButton#primary:focus { border-color: #2361b0; }
QLineEdit, QComboBox {
    background: #ffffff; border: 1px solid #cbd5e1;
    border-radius: 5px; padding: 5px 7px; selection-background-color: #2361b0;
}
QToolTip { background: #ffffff; color: #1e2733; border: 1px solid #cbd5e1; padding: 4px; }
"""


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
    painter.setPen(QPen(QColor("#315982"), 1.3, Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    for vertices in _ICON_STROKES[name]:
        painter.drawPolyline(QPolygonF([QPointF(x, y) for x, y in vertices]))
    painter.end()
    return QIcon(pixmap)
