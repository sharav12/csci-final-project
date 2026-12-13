"""File I/O: CSV import of patients and CSV export of reports."""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path

from ..database import Database
from ..exceptions import FileOperationError, MedicalCenterError
from ..models import User
from .finance import FinancialService
from .patients import EDITABLE_FIELDS, PatientService
from .payments import PaymentService


@dataclass
class ImportResult:
    created: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


class ReportService:
    def __init__(self, db: Database, patients: PatientService, finance: FinancialService,
                 payments: PaymentService):
        self.db = db
        self.patients = patients
        self.finance = finance
        self.payments = payments

    @staticmethod
    def _write(path: str | Path, header: list[str], rows: list[list]) -> Path:
        target = Path(path)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh)
                writer.writerow(header)
                writer.writerows(rows)
        except OSError as exc:
            raise FileOperationError(f"Could not write {target}: {exc}") from exc
        return target

    # ---- exports -----------------------------------------------------------------
    def export_patient_summary(self, user: User, patient_id: str, path: str | Path) -> Path:
        user.require("report.generate")
        s = self.finance.patient_summary(user, patient_id)
        rows = [[c["case_id"], c["status"], c["audit_status"], c["estimate"], c["actual"],
                 c["variance"], c["invoiced"], c["paid"], c["outstanding"]] for c in s["cases"]]
        rows.append(["TOTAL", "", "", s["total_estimated"], s["total_actual"],
                     s["total_actual"] - s["total_estimated"], s["invoiced"], s["paid"], s["outstanding"]])
        rows.append([])
        rows.append(["Approved budget", s["budget"]])
        rows.append(["Remaining budget", s["remaining_budget"]])
        return self._write(path, ["case_id", "status", "audit_status", "estimate", "actual",
                                  "variance", "invoiced", "paid", "outstanding"], rows)

    def export_payments(self, user: User, path: str | Path, start: str | None = None,
                        end: str | None = None) -> Path:
        user.require("report.generate")
        pays = self.payments.list_payments(user, start, end)
        rows = [[p["payment_id"], p["case_id"], p["specialist"], p["basis_amount"], p["rule_type"],
                 p["rate"], p["amount"], p["status"], p["calculated_on"], p["reference"]] for p in pays]
        rows.append(["", "TOTAL", "", "", "", "", round(sum(p["amount"] for p in pays), 2), "", "", ""])
        return self._write(path, ["payment_id", "case_id", "specialist", "basis", "rule", "rate",
                                  "amount", "status", "calculated_on", "reference"], rows)

    def export_cases(self, user: User, path: str | Path) -> Path:
        user.require("report.generate")
        rows = [[r["case_id"], r["patient_id"], r["specialty"], r["specialist"], r["status"],
                 r["audit_status"], r["opened_on"], r["completed_on"] or ""] for r in self.db.all(
            "SELECT c.*, s.name AS specialty, u.full_name AS specialist FROM cases c "
            "JOIN specialties s ON s.specialty_id=c.specialty_id "
            "JOIN specialists sp ON sp.specialist_id=c.specialist_id "
            "JOIN users u ON u.user_id=sp.user_id ORDER BY c.case_id")]
        return self._write(path, ["case_id", "patient_id", "specialty", "specialist", "status",
                                  "audit_status", "opened_on", "completed_on"], rows)

    def export_appointments(self, user: User, path: str | Path) -> Path:
        user.require("report.generate")
        rows = [[r["appointment_id"], r["patient_id"], r["start_time"], r["duration_min"],
                 r["appt_type"], r["status"], r["room"] or ""] for r in self.db.all(
            "SELECT * FROM appointments ORDER BY start_time")]
        return self._write(path, ["appointment_id", "patient_id", "start", "duration_min", "type",
                                  "status", "room"], rows)

    # ---- import ---------------------------------------------------------------------
    def import_patients(self, user: User, path: str | Path) -> ImportResult:
        """Create patients from a CSV file. Bad rows are reported, valid rows are still imported."""
        user.require("patient.create")
        source = Path(path)
        if not source.is_file():
            raise FileOperationError(f"File not found: {source}")
        result = ImportResult()
        try:
            with source.open(newline="", encoding="utf-8-sig") as fh:
                reader = csv.DictReader(fh)
                missing = {"first_name", "last_name", "dob"} - set(reader.fieldnames or [])
                if missing:
                    raise FileOperationError(f"CSV is missing required column(s): {', '.join(sorted(missing))}")
                for line_no, row in enumerate(reader, start=2):
                    data = {k: (row.get(k) or "") for k in EDITABLE_FIELDS}
                    try:
                        result.created.append(self.patients.create(user, data))
                    except MedicalCenterError as exc:
                        result.errors.append(f"Line {line_no}: {exc}")
        except (OSError, UnicodeDecodeError, csv.Error) as exc:
            raise FileOperationError(f"Could not read {source}: {exc}") from exc
        return result
