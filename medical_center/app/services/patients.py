"""Patient registration, search and (locked) updates."""
from __future__ import annotations

from ..clock import to_iso
from ..database import Database
from ..exceptions import ConflictError, NotFoundError, ValidationError
from ..models import User
from ..validators import (optional_text, parse_date, require_text, validate_email,
                          validate_phone)
from .audit import AuditService
from .locking import LockManager

EDITABLE_FIELDS = ("first_name", "last_name", "dob", "phone", "email", "address",
                   "emergency_contact", "medical_notes")


class PatientService:
    def __init__(self, db: Database, audit: AuditService, locks: LockManager):
        self.db = db
        self.audit = audit
        self.locks = locks

    # ---- validation ------------------------------------------------------
    def _clean(self, data: dict, partial: bool = False) -> dict:
        out: dict = {}
        for key in EDITABLE_FIELDS:
            if partial and key not in data:
                continue
            value = data.get(key, "")
            if key in ("first_name", "last_name"):
                out[key] = require_text(value, key.replace("_", " ").title(), 60)
            elif key == "dob":
                d = parse_date(value, "Date of birth")
                if d > self.db.clock.now().date():
                    raise ValidationError("Date of birth cannot be in the future.")
                out[key] = d.isoformat()
            elif key == "phone":
                out[key] = validate_phone(value)
            elif key == "email":
                out[key] = validate_email(value)
            else:
                out[key] = optional_text(value, key.replace("_", " ").title(), 1000)
        unknown = set(data) - set(EDITABLE_FIELDS)
        if unknown:
            raise ValidationError(f"Unknown field(s): {', '.join(sorted(unknown))}")
        return out

    # ---- operations ------------------------------------------------------
    def create(self, user: User, data: dict) -> str:
        user.require("patient.create")
        clean = self._clean(data)
        with self.db.transaction():
            dup = self.db.one(
                "SELECT patient_id FROM patients WHERE lower(first_name)=lower(?) "
                "AND lower(last_name)=lower(?) AND dob=?",
                (clean["first_name"], clean["last_name"], clean["dob"]))
            if dup:
                raise ConflictError(
                    f"A patient with the same name and date of birth already exists ({dup['patient_id']}).")
            row = self.db.one("SELECT MAX(CAST(SUBSTR(patient_id,5) AS INTEGER)) AS m FROM patients")
            patient_id = f"PAT-{(row['m'] or 0) + 1:04d}"
            self.db.execute(
                "INSERT INTO patients (patient_id, first_name, last_name, dob, phone, email, address, "
                "emergency_contact, medical_notes, registered_on) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (patient_id, clean["first_name"], clean["last_name"], clean["dob"], clean["phone"],
                 clean["email"], clean["address"], clean["emergency_contact"],
                 clean["medical_notes"], to_iso(self.db.clock.now())))
            self.audit.log(user.user_id, "patient", patient_id, "CREATE",
                           new={k: clean[k] for k in ("first_name", "last_name", "dob")})
        return patient_id

    def get(self, user: User, patient_id: str) -> dict:
        user.require("patient.view")
        row = self.db.one("SELECT * FROM patients WHERE patient_id=?", (patient_id,))
        if row is None:
            raise NotFoundError(f"Patient {patient_id} does not exist.")
        return dict(row)

    def search(self, user: User, query: str = "") -> list[dict]:
        user.require("patient.view")
        like = f"%{(query or '').strip().lower()}%"
        rows = self.db.all(
            "SELECT patient_id, first_name, last_name, dob, phone, email FROM patients "
            "WHERE lower(patient_id) LIKE ? OR lower(first_name) LIKE ? OR lower(last_name) LIKE ? "
            "OR lower(first_name || ' ' || last_name) LIKE ? ORDER BY last_name, first_name",
            (like, like, like, like))
        return [dict(r) for r in rows]

    def update(self, user: User, patient_id: str, changes: dict, expected_version: int) -> dict:
        """Update general patient data. Requires the edit lock AND an up-to-date version,
        so one user can never overwrite another user's changes."""
        user.require("patient.edit")
        clean = self._clean(changes, partial=True)
        if not clean:
            raise ValidationError("Nothing to update.")
        with self.db.transaction():
            self.locks.require(user, patient_id)
            row = self.db.one("SELECT * FROM patients WHERE patient_id=?", (patient_id,))
            if row is None:
                raise NotFoundError(f"Patient {patient_id} does not exist.")
            if row["version"] != expected_version:
                raise ConflictError(
                    "This record was changed by someone else since you opened it. "
                    "Reload the latest data and try again.")
            old = {k: row[k] for k in clean if row[k] != clean[k]}
            new = {k: clean[k] for k in old}
            if new:
                sets = ", ".join(f"{k}=?" for k in new)
                self.db.execute(
                    f"UPDATE patients SET {sets}, version=version+1 WHERE patient_id=?",
                    (*new.values(), patient_id))
                self.audit.log(user.user_id, "patient", patient_id, "UPDATE", old=old, new=new)
            return dict(self.db.one("SELECT * FROM patients WHERE patient_id=?", (patient_id,)))

    def specialists_of(self, user: User, patient_id: str) -> list[dict]:
        """All specialists/departments associated with the patient (cases or appointments)."""
        user.require("patient.view")
        rows = self.db.all(
            "SELECT DISTINCT u.full_name AS specialist, s.name AS department FROM ("
            " SELECT specialist_id FROM cases WHERE patient_id=? "
            " UNION SELECT specialist_id FROM appointments WHERE patient_id=?) x "
            "JOIN specialists sp ON sp.specialist_id=x.specialist_id "
            "JOIN users u ON u.user_id=sp.user_id "
            "JOIN specialties s ON s.specialty_id=sp.specialty_id ORDER BY department",
            (patient_id, patient_id))
        return [dict(r) for r in rows]
