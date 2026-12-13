"""Exclusive edit lock on a patient record.

The lock lives in the record_locks table and is taken inside a
BEGIN IMMEDIATE transaction, so two application instances (two processes)
can never both obtain it. A lock is a lease: it expires after a configurable
timeout, which recovers from crashed or abandoned sessions.
"""
from __future__ import annotations

from datetime import timedelta

from ..clock import from_iso, to_iso
from ..database import Database
from ..exceptions import LockLostError, NotFoundError, RecordLockedError, ValidationError
from ..models import LockInfo, User
from .audit import AuditService

DEFAULT_TIMEOUT_MIN = 15


class LockManager:
    def __init__(self, db: Database, audit: AuditService):
        self.db = db
        self.audit = audit

    # ---- configuration ---------------------------------------------------
    def timeout_minutes(self) -> int:
        row = self.db.one("SELECT value FROM settings WHERE key='lock_timeout_minutes'")
        return int(row["value"]) if row else DEFAULT_TIMEOUT_MIN

    def set_timeout(self, admin: User, minutes: int) -> None:
        admin.require("config.manage")
        if not 1 <= int(minutes) <= 240:
            raise ValidationError("Lock timeout must be between 1 and 240 minutes.")
        with self.db.transaction():
            self.db.execute(
                "INSERT INTO settings(key,value) VALUES('lock_timeout_minutes',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(int(minutes)),))
            self.audit.log(admin.user_id, "settings", "lock_timeout_minutes", "UPDATE",
                           new={"minutes": int(minutes)})

    # ---- lock operations -------------------------------------------------
    def acquire(self, user: User, patient_id: str) -> LockInfo:
        """Take (or renew) the edit lock. Raises RecordLockedError if held by someone else."""
        user.require("patient.edit")
        with self.db.transaction():
            if not self.db.one("SELECT 1 FROM patients WHERE patient_id=?", (patient_id,)):
                raise NotFoundError(f"Patient {patient_id} does not exist.")
            now = self.db.clock.now()
            expiry = now + timedelta(minutes=self.timeout_minutes())
            row = self.db.one(
                "SELECT l.*, u.full_name FROM record_locks l "
                "JOIN users u ON u.user_id = l.locked_by WHERE l.patient_id=?", (patient_id,))
            if row is not None and row["status"] == "ACTIVE":
                if from_iso(row["expiry"]) <= now:
                    self.db.execute("UPDATE record_locks SET status='EXPIRED' WHERE patient_id=?",
                                    (patient_id,))
                    self.audit.log(row["locked_by"], "patient", patient_id, "LOCK_EXPIRED")
                elif row["locked_by"] == user.user_id:
                    self.db.execute("UPDATE record_locks SET expiry=? WHERE patient_id=?",
                                    (to_iso(expiry), patient_id))          # renew lease
                    return LockInfo(patient_id, user.user_id, user.full_name,
                                    from_iso(row["lock_start"]), expiry)
                else:
                    raise RecordLockedError(row["full_name"], from_iso(row["expiry"]))
            self.db.execute(
                "INSERT INTO record_locks (patient_id, locked_by, lock_start, expiry, status) "
                "VALUES (?,?,?,?, 'ACTIVE') ON CONFLICT(patient_id) DO UPDATE SET "
                "locked_by=excluded.locked_by, lock_start=excluded.lock_start, "
                "expiry=excluded.expiry, status='ACTIVE'",
                (patient_id, user.user_id, to_iso(now), to_iso(expiry)))
            self.audit.log(user.user_id, "patient", patient_id, "LOCK_ACQUIRED",
                           new={"expiry": to_iso(expiry)})
            return LockInfo(patient_id, user.user_id, user.full_name, now, expiry)

    def release(self, user: User, patient_id: str) -> bool:
        """Release the lock if this user holds it. Returns True if a lock was released."""
        with self.db.transaction():
            row = self.db.one("SELECT * FROM record_locks WHERE patient_id=?", (patient_id,))
            if row is None or row["status"] != "ACTIVE" or row["locked_by"] != user.user_id:
                return False
            self.db.execute("UPDATE record_locks SET status='RELEASED' WHERE patient_id=?",
                            (patient_id,))
            self.audit.log(user.user_id, "patient", patient_id, "LOCK_RELEASED")
            return True

    def current(self, patient_id: str) -> LockInfo | None:
        """The active, unexpired lock on this record (None if the record is free)."""
        row = self.db.one(
            "SELECT l.*, u.full_name FROM record_locks l "
            "JOIN users u ON u.user_id = l.locked_by WHERE l.patient_id=?", (patient_id,))
        if row is None or row["status"] != "ACTIVE":
            return None
        if from_iso(row["expiry"]) <= self.db.clock.now():
            return None
        return LockInfo(patient_id, row["locked_by"], row["full_name"],
                        from_iso(row["lock_start"]), from_iso(row["expiry"]))

    def require(self, user: User, patient_id: str) -> LockInfo:
        """Raise LockLostError unless `user` currently holds a valid lock."""
        info = self.current(patient_id)
        if info is None or info.holder_id != user.user_id:
            raise LockLostError(
                "You do not hold the edit lock for this patient record (it may have expired). "
                "Open the record for editing again.")
        return info
