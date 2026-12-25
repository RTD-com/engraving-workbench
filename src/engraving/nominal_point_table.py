"""Read-only presentation of nominal sample states returned by S22, without a model or commands."""

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTableWidget, QTableWidgetItem

_NOMINAL_STATES = {"unreached": "未获名义触达证据", "contact_only": "仅接触", "lowered": "名义高度降低"}


def point_table(name):
    table = QTableWidget(0, 7, objectName=name)
    table.setAccessibleName("名义样点状态、工件坐标和对应原切段索引")
    table.setHorizontalHeaderLabels(("样点", "X (mm)", "Y (mm)", "名义状态", "Z (mm)",
                                    "首触动作", "末降动作"))
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    table.horizontalHeader().setStretchLastSection(True)
    table.verticalHeader().hide()
    return table


def fill_point_table(table, samples):
    with QSignalBlocker(table):
        table.setRowCount(len(samples))
        for row, sample in enumerate(samples):
            values = (row + 1, *sample["xy_mm"], _NOMINAL_STATES[sample["status"]], sample["z_mm"],
                      sample["first_contact_action_index"], sample["last_lowering_action_index"])
            for col, value in enumerate(values):
                item = QTableWidgetItem("—" if value is None else str(value))
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, sample)
                table.setItem(row, col, item)
        table.setCurrentCell(-1, -1)
