"""Cases, specialty clinical records, treatment plans and attachments."""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from ..clock import to_iso
from ..database import Database
from ..exceptions import (FileOperationError, NotFoundError, PermissionDeniedError,
                          ValidationError)
from ..forms import get_form
from ..models import User
from ..validators import money_to_float, optional_text, require_text, to_money
from .audit import AuditService
from .finance import FinancialService
from .locking import LockManager

ALLOWED_EXTENSIONS = {".png", ".jpg", ".jpeg", ".pdf", ".txt", ".dcm"}
MAX_FILE_BYTES = 10 * 1024 * 1024


class CaseService:
    def __init__(self, db: Database, audit: AuditService, locks: LockManager,
                 finance: FinancialService, attachments_dir: str | Path):
        self.db = db
        self.audit = audit
        self.locks = locks
        self.finance = finance
        self.attachments_dir = Path(attachments_dir)

    # ---- helpers ----------------------------------------------------------
    def _case(self, case_id: str):
        row = self.db.one("SELECT * FROM cases WHERE case_id=?", (case_id,))
        if row is None:
            raise NotFoundError(f"Case {case_id} does not exist.")
        return row

    def _owned_open_case(self, user: User, case_id: str):
        """The case must belong to this specialist, be open, and the patient lock must be held."""
        case = self._case(case_id)
        if not user.is_specialist or user.specialist_id != case["specialist_id"]:
            raise PermissionDeniedError("Only the responsible specialist can change this case.")
        if case["status"] != "Open":
            raise ValidationError("This case is completed and can no longer be changed.")
        self.locks.require(user, case["patient_id"])
        return case

    # ---- case lifecycle -----------------------------------------------------
    def create_case(self, user: User, patient_id: str, diagnosis: str = "") -> str:
        """A specialist opens a new case for a patient (in the specialist's own specialty)."""
        user.require("case.create")
        if not user.is_specialist:
            raise PermissionDeniedError("Only specialists can open cases.")
        with self.db.transaction():
            if not self.db.one("SELECT 1 FROM patients WHERE patient_id=?", (patient_id,)):
                raise NotFoundError(f"Patient {patient_id} does not exist.")
            self.locks.require(user, patient_id)
            prefix = user.specialty_code
            row = self.db.one(
                "SELECT MAX(CAST(SUBSTR(case_id, ?) AS INTEGER)) AS m FROM cases WHERE case_id LIKE ?",
                (len(prefix) + 2, f"{prefix}-%"))
            case_id = f"{prefix}-{(row['m'] or 0) + 1:03d}"
            self.db.execute(
                "INSERT INTO cases (case_id, patient_id, specialty_id, specialist_id, diagnosis, opened_on) "
                "VALUES (?,?,?,?,?,?)",
                (case_id, patient_id, user.specialty_id, user.specialist_id,
                 optional_text(diagnosis, "Diagnosis", 500), to_iso(self.db.clock.now())))
            self.audit.log(user.user_id, "case", case_id, "CREATE",
                           new={"patient": patient_id, "specialty": prefix})
            return case_id

    def set_diagnosis(self, user: User, case_id: str, diagnosis: str) -> None:
        user.require("case.edit")
        with self.db.transaction():
            case = self._owned_open_case(user, case_id)
            new = require_text(diagnosis, "Diagnosis", 500)
            self.db.execute("UPDATE cases SET diagnosis=? WHERE case_id=?", (new, case_id))
            self.audit.log(user.user_id, "case", case_id, "DIAGNOSIS",
                           old={"diagnosis": case["diagnosis"]}, new={"diagnosis": new})

    def add_clinical_record(self, user: User, case_id: str, data: dict, observations: str = "") -> int:
        """Store the specialty-specific form, validated by the specialty's own template."""
        user.require("case.edit")
        with self.db.transaction():
            case = self._owned_open_case(user, case_id)
            spec = self.db.one("SELECT template_key FROM specialties WHERE specialty_id=?",
                               (case["specialty_id"],))
            cleaned = get_form(spec["template_key"]).validate(data)
            cur = self.db.execute(
                "INSERT INTO clinical_records (case_id, kind, data, observations, created_by, created_on) "
                "VALUES (?,?,?,?,?,?)",
                (case_id, "FORM", json.dumps(cleaned, ensure_ascii=False),
                 optional_text(observations, "Observations", 2000), user.user_id,
                 to_iso(self.db.clock.now())))
            self.audit.log(user.user_id, "case", case_id, "CLINICAL_RECORD", new=cleaned)
            return cur.lastrowid

    def add_progress_note(self, user: User, case_id: str, note: str) -> int:
        user.require("case.edit")
        text = require_text(note, "Progress note", 2000)
        with self.db.transaction():
            self._owned_open_case(user, case_id)
            cur = self.db.execute(
                "INSERT INTO clinical_records (case_id, kind, observations, created_by, created_on) "
                "VALUES (?,?,?,?,?)",
                (case_id, "PROGRESS", text, user.user_id, to_iso(self.db.clock.now())))
            self.audit.log(user.user_id, "case", case_id, "PROGRESS_NOTE")
            return cur.lastrowid

    def add_treatment_plan(self, user: User, case_id: str, procedures: list[str],
                           sessions: int, estimated_cost) -> tuple[int, list[str]]:
        """Propose a treatment with an ESTIMATED cost. Returns (plan_id, budget warnings)."""
        user.require("case.edit")
        procs = [p.strip() for p in procedures if p and p.strip()]
        if not procs:
            raise ValidationError("At least one procedure is required.")
        if int(sessions) < 1:
            raise ValidationError("Sessions must be at least 1.")
        cost = to_money(estimated_cost, "Estimated cost")
        with self.db.transaction():
            case = self._owned_open_case(user, case_id)
            cur = self.db.execute(
                "INSERT INTO treatment_plans (case_id, procedures, procedure_count, sessions, "
                "estimated_cost, created_on) VALUES (?,?,?,?,?,?)",
                (case_id, "; ".join(procs), len(procs), int(sessions),
                 money_to_float(cost), to_iso(self.db.clock.now())))
            self.audit.log(user.user_id, "case", case_id, "ESTIMATE_PROPOSED",
                           new={"estimate": str(cost), "procedures": procs})
            return cur.lastrowid, self.finance.budget_warnings(case["patient_id"])

    def approve_plan(self, user: User, plan_id: int, approve: bool = True) -> None:
        """Administration approves or rejects a proposed estimate."""
        user.require("estimate.approve")
        with self.db.transaction():
            plan = self.db.one("SELECT * FROM treatment_plans WHERE plan_id=?", (plan_id,))
            if plan is None:
                raise NotFoundError(f"Treatment plan {plan_id} does not exist.")
            status = "Approved" if approve else "Rejected"
            self.db.execute(
                "UPDATE treatment_plans SET approval_status=?, approved_by=?, approved_on=? WHERE plan_id=?",
                (status, user.user_id, to_iso(self.db.clock.now()), plan_id))
            self.audit.log(user.user_id, "case", plan["case_id"], "ESTIMATE_" + status.upper(),
                           old={"status": plan["approval_status"]},
                           new={"status": status, "estimate": plan["estimated_cost"]})

    def add_attachment(self, user: User, case_id: str, source_path: str | Path,
                       description: str = "") -> int:
        """Copy an image/document into the application's attachment folder and link it to the case."""
        user.require("case.edit")
        src = Path(source_path)
        if not src.is_file():
            raise FileOperationError(f"File not found: {src}")
        if src.suffix.lower() not in ALLOWED_EXTENSIONS:
            raise FileOperationError(
                f"File type '{src.suffix}' is not allowed ({', '.join(sorted(ALLOWED_EXTENSIONS))}).")
        if src.stat().st_size > MAX_FILE_BYTES:
            raise FileOperationError("File is larger than 10 MB.")
        with self.db.transaction():
            case = self._owned_open_case(user, case_id)
            safe = re.sub(r"[^A-Za-z0-9._-]", "_", src.name)
            stamp = self.db.clock.now().strftime("%Y%m%d%H%M%S")
            dest_dir = self.attachments_dir / case["patient_id"] / case_id
            try:
                dest_dir.mkdir(parents=True, exist_ok=True)
                dest = dest_dir / f"{stamp}_{safe}"
                shutil.copy2(src, dest)
            except OSError as exc:
                raise FileOperationError(f"Could not store the file: {exc}") from exc
            cur = self.db.execute(
                "INSERT INTO attachments (case_id, patient_id, file_path, file_type, description, "
                "uploaded_by, uploaded_on) VALUES (?,?,?,?,?,?,?)",
                (case_id, case["patient_id"], str(dest), src.suffix.lower().lstrip("."),
                 optional_text(description, "Description", 300), user.user_id,
                 to_iso(self.db.clock.now())))
            self.audit.log(user.user_id, "case", case_id, "ATTACHMENT", new={"file": safe})
            return cur.lastrowid

    def complete_case(self, user: User, case_id: str, variance_note: str = "") -> None:
        """Mark a case completed. Requires recorded actual costs and an explanation
        if the actual cost differs from the estimate."""
        user.require("case.edit")
        with self.db.transaction():
            self._owned_open_case(user, case_id)
            summary = self.finance.case_summary(user, case_id)
            if summary["actual"] <= 0:
                raise ValidationError("Record the actual cost before completing the case.")
            note = optional_text(variance_note, "Variance explanation", 500)
            if summary["variance"] != 0 and not note:
                raise ValidationError(
                    f"Actual cost differs from the estimate by {summary['variance']}. "
                    f"Please explain the difference.")
            self.db.execute(
                "UPDATE cases SET status='Completed', completed_on=?, variance_note=? WHERE case_id=?",
                (to_iso(self.db.clock.now()), note, case_id))
            self.audit.log(user.user_id, "case", case_id, "COMPLETED",
                           new={"actual": str(summary["actual"]), "estimate": str(summary["estimate"]),
                                "note": note})

    # ---- queries --------------------------------------------------------------
    def list_cases(self, user: User, patient_id: str) -> list[dict]:
        user.require("case.view")
        rows = self.db.all(
            "SELECT c.*, s.name AS specialty, u.full_name AS specialist FROM cases c "
            "JOIN specialties s ON s.specialty_id=c.specialty_id "
            "JOIN specialists sp ON sp.specialist_id=c.specialist_id "
            "JOIN users u ON u.user_id=sp.user_id WHERE c.patient_id=? ORDER BY c.case_id",
            (patient_id,))
        result = []
        for r in rows:
            d = dict(r)
            owns = user.is_specialist and user.specialist_id == r["specialist_id"]
            if not owns:                       # clinical content is private to the specialist
                d["diagnosis"] = ""
            result.append(d)
        return result

    def get_detail(self, user: User, case_id: str) -> dict:
        """Full clinical detail of a case: only the responsible specialist may read it."""
        user.require("clinical.view")
        case = self._case(case_id)
        if not user.is_specialist or user.specialist_id != case["specialist_id"]:
            raise PermissionDeniedError("Clinical details are visible only to the responsible specialist.")
        records = []
        for r in self.db.all("SELECT * FROM clinical_records WHERE case_id=? ORDER BY record_id", (case_id,)):
            d = dict(r)
            d["data"] = json.loads(d["data"] or "{}")
            records.append(d)
        return {
            "case": dict(case),
            "records": records,
            "plans": [dict(r) for r in self.db.all(
                "SELECT * FROM treatment_plans WHERE case_id=? ORDER BY plan_id", (case_id,))],
            "attachments": [dict(r) for r in self.db.all(
                "SELECT * FROM attachments WHERE case_id=? ORDER BY attachment_id", (case_id,))],
        }

    def form_for_case(self, user: User, case_id: str):
        """The specialty clinical form (template) that belongs to this case."""
        user.require("case.view")
        case = self._case(case_id)
        spec = self.db.one("SELECT template_key FROM specialties WHERE specialty_id=?",
                           (case["specialty_id"],))
        return get_form(spec["template_key"])

    def pending_plans(self, user: User) -> list[dict]:
        user.require("estimate.approve")
        return [dict(r) for r in self.db.all(
            "SELECT tp.plan_id, tp.case_id, c.patient_id, tp.procedures, tp.estimated_cost "
            "FROM treatment_plans tp JOIN cases c ON c.case_id=tp.case_id "
            "WHERE tp.approval_status='Pending' ORDER BY tp.plan_id")]
