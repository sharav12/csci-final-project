"""ServiceHub: builds the database and all services once; the GUI, tests and
demo scripts all talk to the application through this single object."""
from __future__ import annotations

from pathlib import Path

from .clock import Clock
from .database import Database
from .services.appointments import AppointmentService, MockNotifier, Notifier, ReminderService
from .services.audit import AuditService
from .services.auth import AuthService
from .services.cases import CaseService
from .services.finance import FinancialService
from .services.locking import LockManager
from .services.patients import PatientService
from .services.payments import PaymentService
from .services.reports import ReportService

DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"


class ServiceHub:
    def __init__(self, db_path: str | Path | None = None, attachments_dir: str | Path | None = None,
                 clock: Clock | None = None, notifier: Notifier | None = None):
        data_dir = DEFAULT_DATA_DIR
        self.db_path = str(db_path) if db_path is not None else str(data_dir / "medical_center.db")
        self.attachments_dir = Path(attachments_dir) if attachments_dir else data_dir / "attachments"
        self.db = Database(self.db_path, clock)
        self.audit = AuditService(self.db)
        self.auth = AuthService(self.db, self.audit)
        self.locks = LockManager(self.db, self.audit)
        self.patients = PatientService(self.db, self.audit, self.locks)
        self.finance = FinancialService(self.db, self.audit, self.locks)
        self.cases = CaseService(self.db, self.audit, self.locks, self.finance, self.attachments_dir)
        self.payments = PaymentService(self.db, self.audit, self.finance)
        self.appointments = AppointmentService(self.db, self.audit)
        self.notifier = notifier or MockNotifier(log_file=data_dir / "notifications.log")
        self.reminders = ReminderService(self.db, self.audit, self.notifier)
        self.reports = ReportService(self.db, self.patients, self.finance, self.payments)

    def close(self) -> None:
        self.db.close()
