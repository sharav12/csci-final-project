"""Main window: holds the logged-in user, the current patient and the edit lock."""
from __future__ import annotations

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QMainWindow, QPushButton, QTabWidget,
                               QVBoxLayout, QWidget)

from app.context import ServiceHub
from app.exceptions import MedicalCenterError
from app.models import User

from .helpers import info
from .tabs import (AdminTab, AppointmentsTab, AuditTab, CasesTab, FinanceTab, PatientsTab)


class Session(QObject):
    """State shared by all tabs."""
    patient_changed = Signal()      # another patient was selected, or its data changed
    lock_changed = Signal()         # this user acquired / released the edit lock

    def __init__(self, hub: ServiceHub, user: User):
        super().__init__()
        self.hub = hub
        self.user = user
        self.patient_id: str | None = None
        self.held_lock: str | None = None     # patient id this window currently has locked

    @property
    def editing_current(self) -> bool:
        return self.held_lock is not None and self.held_lock == self.patient_id


class MainWindow(QMainWindow):
    LEASE_RENEW_MS = 60_000

    def __init__(self, hub: ServiceHub, user: User):
        super().__init__()
        self.session = Session(hub, user)
        self.setWindowTitle(f"Medical Center Management System - {user.full_name} ({user.role_label})")
        self.resize(1240, 800)
        central = QWidget()
        central.setObjectName("central")
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_header(user))
        tabs = QTabWidget()
        body = QVBoxLayout()
        body.setContentsMargins(14, 12, 14, 8)
        body.addWidget(tabs)
        outer.addLayout(body)
        self.setCentralWidget(central)

        if user.can("patient.view"):
            tabs.addTab(PatientsTab(self.session), "Patients")
        if user.can("case.view"):
            tabs.addTab(CasesTab(self.session), "Cases")
        if user.can("appointment.view"):
            tabs.addTab(AppointmentsTab(self.session), "Appointments")
        if user.can("finance.view"):
            tabs.addTab(FinanceTab(self.session), "Budget && Finance")
        if user.can("user.manage") or user.can("config.manage"):
            tabs.addTab(AdminTab(self.session), "Administration")
        if user.can("audit.view"):
            tabs.addTab(AuditTab(self.session), "Audit log")

        self.status_label = QLabel()
        self.statusBar().addPermanentWidget(self.status_label)
        self.session.lock_changed.connect(self._update_status)
        self.session.patient_changed.connect(self._update_status)
        self._update_status()

        # keep the edit lease alive while the user keeps the record open
        self.timer = QTimer(self)
        self.timer.setInterval(self.LEASE_RENEW_MS)
        self.timer.timeout.connect(self._renew_lock)
        self.timer.start()

    def _build_header(self, user: User) -> QFrame:
        header = QFrame()
        header.setObjectName("header")
        lay = QHBoxLayout(header)
        lay.setContentsMargins(20, 12, 20, 12)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        title = QLabel("Medical Center")
        title.setObjectName("appTitle")
        subtitle = QLabel("Management System")
        subtitle.setObjectName("appSubtitle")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        lay.addLayout(titles)
        lay.addStretch(1)
        chip = QLabel(f"{user.full_name}  |  {user.role_label}")
        chip.setObjectName("userChip")
        lay.addWidget(chip)
        logout = QPushButton("Log out")
        logout.clicked.connect(self.close)
        lay.addWidget(logout)
        return header

    def _update_status(self):
        s = self.session
        parts = [f"User: {s.user.username}"]
        if s.patient_id:
            parts.append(f"Patient: {s.patient_id}")
        if s.held_lock:
            parts.append(f"EDITING {s.held_lock} (you hold the lock)")
        self.status_label.setText("   |   ".join(parts))

    def _renew_lock(self):
        s = self.session
        if not s.held_lock:
            return
        try:
            lock = s.hub.locks.acquire(s.user, s.held_lock)       # same user -> renews the lease
            self.statusBar().showMessage(f"Edit lock renewed until {lock.expiry:%H:%M}", 4000)
        except MedicalCenterError as exc:
            s.held_lock = None
            s.lock_changed.emit()
            info(self, "Edit lock lost", str(exc))

    def closeEvent(self, event):
        s = self.session
        if s.held_lock:
            try:
                s.hub.locks.release(s.user, s.held_lock)
            except MedicalCenterError:
                pass
        event.accept()
