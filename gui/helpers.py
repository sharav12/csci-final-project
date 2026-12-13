"""Shared GUI helpers: .ui loading, generic form dialog, error handling, tables."""
from __future__ import annotations

import functools
import logging
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QDateTime, QFile, QIODevice, Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDateTimeEdit, QDialog,
                               QDialogButtonBox, QFormLayout, QFrame, QLabel, QLineEdit, QMessageBox,
                               QPlainTextEdit, QSpinBox, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from app.exceptions import FileOperationError, MedicalCenterError

UI_DIR = Path(__file__).resolve().parent / "ui"
log = logging.getLogger("medical_center.gui")


def load_ui(name: str, parent=None):
    """Load a Qt Designer .ui file (gui/ui/<name>)."""
    file = QFile(str(UI_DIR / name))
    if not file.open(QIODevice.OpenModeFlag.ReadOnly):
        raise FileOperationError(f"Cannot open UI file {name}")
    try:
        widget = QUiLoader().load(file, parent)
    finally:
        file.close()
    if widget is None:
        raise FileOperationError(f"UI file {name} could not be loaded")
    return widget


def guarded(func):
    """Slot decorator: business errors become friendly dialogs, bugs are logged and shown."""
    @functools.wraps(func)
    def wrapper(self, *_ignored):
        try:
            return func(self)
        except MedicalCenterError as exc:
            QMessageBox.warning(self, "Cannot complete this action", str(exc))
        except Exception as exc:                              # noqa: BLE001 - last line of defence
            log.exception("Unexpected error in %s", func.__name__)
            QMessageBox.critical(self, "Unexpected error", f"{type(exc).__name__}: {exc}")
    return wrapper


def info(parent, title: str, text: str) -> None:
    QMessageBox.information(parent, title, text)


def confirm(parent, title: str, text: str) -> bool:
    answer = QMessageBox.question(parent, title, text)
    return answer == QMessageBox.StandardButton.Yes


def money(value) -> str:
    return f"{float(value):,.2f}"


class FormDialog(QDialog):
    """Builds an input dialog from a list of field descriptions.

    field = {"key", "label", "kind": text|password|multiline|choice|int|datetime,
             "choices": [str | (label, value)], "default", "min", "max", "placeholder"}
    """

    def __init__(self, title: str, fields: list[dict], parent=None, intro: str = ""):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(440)
        layout = QVBoxLayout(self)
        if intro:
            label = QLabel(intro)
            label.setWordWrap(True)
            layout.addWidget(label)
        form = QFormLayout()
        layout.addLayout(form)
        self._widgets: dict[str, tuple[str, object]] = {}
        for f in fields:
            kind = f.get("kind", "text")
            default = f.get("default", "")
            if kind in ("text", "password"):
                widget = QLineEdit(str(default))
                widget.setPlaceholderText(f.get("placeholder", ""))
                if kind == "password":
                    widget.setEchoMode(QLineEdit.EchoMode.Password)
            elif kind == "multiline":
                widget = QPlainTextEdit(str(default))
                widget.setFixedHeight(90)
            elif kind == "choice":
                widget = QComboBox()
                for choice in f.get("choices", []):
                    text, value = choice if isinstance(choice, tuple) else (choice, choice)
                    widget.addItem(str(text), value)
                if default != "":
                    index = widget.findData(default)
                    widget.setCurrentIndex(max(index, 0))
            elif kind == "int":
                widget = QSpinBox()
                widget.setRange(f.get("min", 0), f.get("max", 100000))
                widget.setValue(int(default or f.get("min", 0)))
            elif kind == "datetime":
                widget = QDateTimeEdit(QDateTime.currentDateTime().addDays(1))
                widget.setCalendarPopup(True)
                widget.setDisplayFormat("yyyy-MM-dd HH:mm")
            else:
                raise ValueError(f"Unknown field kind {kind}")
            form.addRow(f["label"], widget)
            self._widgets[f["key"]] = (kind, widget)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setProperty("kind", "primary")
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(12)
        layout.addWidget(buttons)

    def values(self) -> dict:
        out: dict = {}
        for key, (kind, widget) in self._widgets.items():
            if kind in ("text", "password"):
                out[key] = widget.text().strip()
            elif kind == "multiline":
                out[key] = widget.toPlainText().strip()
            elif kind == "choice":
                out[key] = widget.currentData()
            elif kind == "int":
                out[key] = widget.value()
            elif kind == "datetime":
                out[key] = datetime.strptime(widget.dateTime().toString("yyyy-MM-dd HH:mm"), "%Y-%m-%d %H:%M")
        return out


def ask(parent, title: str, fields: list[dict], intro: str = "") -> dict | None:
    """Show a FormDialog; return the entered values or None if cancelled."""
    dialog = FormDialog(title, fields, parent, intro)
    if dialog.exec() == QDialog.DialogCode.Accepted:
        return dialog.values()
    return None


def make_table(headers: list[str]) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setAlternatingRowColors(True)
    table.horizontalHeader().setStretchLastSection(True)
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(32)
    table.setShowGrid(False)
    table.setWordWrap(False)
    return table


def fill_table(table: QTableWidget, rows: list[list], keys: list | None = None) -> None:
    """Fill a table; `keys[i]` is stored on row i (read back with selected_key)."""
    table.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            item = QTableWidgetItem("" if value is None else str(value))
            color = STATUS_COLORS.get(item.text())
            if color:                                  # colour-code status words
                item.setForeground(QBrush(QColor(color)))
                font = item.font()
                font.setBold(True)
                item.setFont(font)
            if keys is not None and c == 0:
                item.setData(Qt.ItemDataRole.UserRole, keys[r])
            table.setItem(r, c, item)
    table.resizeColumnsToContents()


def selected_key(table: QTableWidget):
    row = table.currentRow()
    if row < 0 or table.item(row, 0) is None:
        return None
    return table.item(row, 0).data(Qt.ItemDataRole.UserRole)


# ------------------------------------------------------------------ look & feel helpers
STATUS_COLORS = {
    "Open": "#1F5FA8", "Completed": "#1B6B34", "Approved": "#1B6B34", "Paid": "#1B6B34",
    "Confirmed": "#1B6B34", "Sent": "#1B6B34", "yes": "#1B6B34",
    "Pending": "#8A5A00", "Rejected": "#B3261E", "Cancelled": "#7A8699", "Failed": "#B3261E",
    "Missed": "#B3261E", "NO": "#B3261E",
}


def set_state(widget, state: str) -> None:
    """Change a style-sheet property (e.g. lock banner colour) and re-apply the style."""
    widget.setProperty("state", state)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def page_title(title: str, subtitle: str = "") -> QWidget:
    box = QWidget()
    lay = QVBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(2)
    t = QLabel(title)
    t.setObjectName("pageTitle")
    lay.addWidget(t)
    if subtitle:
        s = QLabel(subtitle)
        s.setObjectName("hint")
        lay.addWidget(s)
    return box


def make_card(title: str):
    """A KPI card: returns (frame, value_label)."""
    frame = QFrame()
    frame.setObjectName("card")
    lay = QVBoxLayout(frame)
    lay.setContentsMargins(14, 10, 14, 10)
    lay.setSpacing(2)
    t = QLabel(title)
    t.setObjectName("cardTitle")
    v = QLabel("-")
    v.setObjectName("cardValue")
    lay.addWidget(t)
    lay.addWidget(v)
    return frame, v
