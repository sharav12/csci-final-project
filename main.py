"""Medical Center Management System - desktop application entry point.

Run:  python main.py
First start creates the database in ./data and loads fictional demo data.
"""
import logging
import sys

from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QLabel, QLineEdit, QMessageBox

from app.context import ServiceHub
from app.exceptions import MedicalCenterError
from app.seed import CREDENTIALS, DEMO_PASSWORD, is_seeded, seed
from gui.helpers import load_ui
from gui.main_window import MainWindow
from gui.style import apply_style


def run_login(hub: ServiceHub):
    """Show the login dialog (designed in Qt Designer: gui/ui/login.ui). Returns a User or None."""
    dialog = load_ui("login.ui")
    username = dialog.findChild(QLineEdit, "lineUsername")
    password = dialog.findChild(QLineEdit, "linePassword")
    error = dialog.findChild(QLabel, "labelError")
    buttons = dialog.findChild(QDialogButtonBox, "buttonBox")
    result = {}

    def attempt():
        try:
            result["user"] = hub.auth.login(username.text(), password.text())
            dialog.accept()
        except MedicalCenterError as exc:
            error.setText(str(exc))
            password.clear()

    buttons.accepted.connect(attempt)
    buttons.rejected.connect(dialog.reject)
    password.returnPressed.connect(attempt)
    if dialog.exec() == QDialog.DialogCode.Accepted:
        return result.get("user")
    return None


def main() -> int:
    logging.basicConfig(level=logging.INFO)
    app = QApplication(sys.argv)
    apply_style(app)
    hub = ServiceHub()
    if not is_seeded(hub):
        seed(hub)
        users = "\n".join(f"  {u}  ({role})" for u, _, role in CREDENTIALS)
        QMessageBox.information(
            None, "Demo data created",
            f"First start: fictional demo data was created.\n\nUsers (password for all: {DEMO_PASSWORD}):\n{users}")
    user = run_login(hub)
    if user is None:
        return 0
    window = MainWindow(hub, user)
    window.show()
    code = app.exec()
    hub.close()
    return code


if __name__ == "__main__":
    sys.exit(main())
