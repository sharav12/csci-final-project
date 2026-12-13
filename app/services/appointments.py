"""Appointments, conflict detection and reminders (mock notifier)."""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime, timedelta
from pathlib import Path

from ..clock import from_iso, to_iso
from ..database import Database
from ..exceptions import (ConflictError, NotFoundError, NotificationError, ValidationError)
from ..models import User
from ..validators import require_text
from .audit import AuditService

STATUSES = ("Pending", "Confirmed", "Completed", "Cancelled", "Missed")
CHANNELS = ("EMAIL", "MESSAGE")


# --------------------------------------------------------------------------
# Notification interface + mock implementation (no real e-mail is ever sent)
# --------------------------------------------------------------------------
class Notifier(ABC):
    @abstractmethod
    def send(self, channel: str, recipient: str, subject: str, body: str) -> None:
        """Deliver a message or raise NotificationError."""


class MockNotifier(Notifier):
    """Stores messages in memory (and optionally appends them to a text file)."""

    def __init__(self, log_file: str | Path | None = None, fail_times: int = 0):
        self.outbox: list[dict] = []
        self.log_file = Path(log_file) if log_file else None
        self.fail_times = fail_times          # simulate provider outages in tests

    def send(self, channel, recipient, subject, body):
        if self.fail_times > 0:
            self.fail_times -= 1
            raise NotificationError("Mock provider unavailable.")
        self.outbox.append({"channel": channel, "to": recipient, "subject": subject, "body": body})
        if self.log_file:
            try:
                self.log_file.parent.mkdir(parents=True, exist_ok=True)
                with self.log_file.open("a", encoding="utf-8") as fh:
                    fh.write(f"[{channel}] to={recipient} | {subject} | {body}\n")
            except OSError as exc:
                raise NotificationError(f"Cannot write notification log: {exc}") from exc


# --------------------------------------------------------------------------
class AppointmentService:
    def __init__(self, db: Database, audit: AuditService):
        self.db = db
        self.audit = audit

    def _get(self, appointment_id: str):
        row = self.db.one("SELECT * FROM appointments WHERE appointment_id=?", (appointment_id,))
        if row is None:
            raise NotFoundError(f"Appointment {appointment_id} does not exist.")
        return row

    def _check_conflicts(self, specialist_id: int, room: str | None, start: datetime,
                         duration: int, ignore_id: str | None = None) -> None:
        end = start + timedelta(minutes=duration)
        rows = self.db.all(
            "SELECT * FROM appointments WHERE status NOT IN ('Cancelled') AND "
            "(specialist_id=? OR (room IS NOT NULL AND room != '' AND room=?))",
            (specialist_id, room or ""))
        for r in rows:
            if r["appointment_id"] == ignore_id:
                continue
            s = from_iso(r["start_time"])
            e = s + timedelta(minutes=r["duration_min"])
            if start < e and s < end:
                who = "specialist" if r["specialist_id"] == specialist_id else f"room {room}"
                raise ConflictError(
                    f"Scheduling conflict: the {who} already has appointment {r['appointment_id']} "
                    f"({s:%Y-%m-%d %H:%M}-{e:%H:%M}).")

    def schedule(self, user: User, patient_id: str, specialist_id: int, start: datetime,
                 duration_min: int, appt_type: str, reminder_offset_min: int = 1440,
                 channel: str = "EMAIL", room: str | None = None) -> str:
        user.require("appointment.manage")
        appt_type = require_text(appt_type, "Appointment type", 60)
        if channel not in CHANNELS:
            raise ValidationError(f"Reminder channel must be one of {', '.join(CHANNELS)}.")
        if not 5 <= int(duration_min) <= 480:
            raise ValidationError("Duration must be between 5 and 480 minutes.")
        if int(reminder_offset_min) < 0:
            raise ValidationError("Reminder offset cannot be negative.")
        if start <= self.db.clock.now():
            raise ValidationError("An appointment must be scheduled in the future.")
        with self.db.transaction():
            if not self.db.one("SELECT 1 FROM patients WHERE patient_id=?", (patient_id,)):
                raise NotFoundError(f"Patient {patient_id} does not exist.")
            spec = self.db.one("SELECT * FROM specialists WHERE specialist_id=?", (specialist_id,))
            if spec is None:
                raise NotFoundError("Specialist not found.")
            self._check_conflicts(specialist_id, room, start, int(duration_min))
            row = self.db.one("SELECT MAX(CAST(SUBSTR(appointment_id,5) AS INTEGER)) AS m FROM appointments")
            appt_id = f"APT-{(row['m'] or 1000) + 1}"
            self.db.execute(
                "INSERT INTO appointments (appointment_id, patient_id, specialist_id, specialty_id, "
                "start_time, duration_min, appt_type, room) VALUES (?,?,?,?,?,?,?,?)",
                (appt_id, patient_id, specialist_id, spec["specialty_id"], to_iso(start),
                 int(duration_min), appt_type, room or None))
            self.db.execute(
                "INSERT INTO reminders (appointment_id, due_at, channel) VALUES (?,?,?)",
                (appt_id, to_iso(start - timedelta(minutes=int(reminder_offset_min))), channel))
            self.audit.log(user.user_id, "appointment", appt_id, "CREATE",
                           new={"patient": patient_id, "start": to_iso(start), "type": appt_type})
            return appt_id

    def reschedule(self, user: User, appointment_id: str, new_start: datetime) -> None:
        user.require("appointment.manage")
        if new_start <= self.db.clock.now():
            raise ValidationError("The new time must be in the future.")
        with self.db.transaction():
            appt = self._get(appointment_id)
            if appt["status"] in ("Cancelled", "Completed", "Missed"):
                raise ValidationError(f"A {appt['status'].lower()} appointment cannot be rescheduled.")
            self._check_conflicts(appt["specialist_id"], appt["room"], new_start,
                                  appt["duration_min"], ignore_id=appointment_id)
            old_start = from_iso(appt["start_time"])
            shift = new_start - old_start
            self.db.execute("UPDATE appointments SET start_time=? WHERE appointment_id=?",
                            (to_iso(new_start), appointment_id))
            for r in self.db.all("SELECT * FROM reminders WHERE appointment_id=? AND status='Pending'",
                                 (appointment_id,)):
                self.db.execute("UPDATE reminders SET due_at=? WHERE reminder_id=?",
                                (to_iso(from_iso(r["due_at"]) + shift), r["reminder_id"]))
            self.audit.log(user.user_id, "appointment", appointment_id, "RESCHEDULE",
                           old={"start": appt["start_time"]}, new={"start": to_iso(new_start)})

    def cancel(self, user: User, appointment_id: str) -> None:
        self.set_status(user, appointment_id, "Cancelled")

    def set_status(self, user: User, appointment_id: str, status: str) -> None:
        user.require("appointment.manage")
        if status not in STATUSES:
            raise ValidationError(f"Status must be one of {', '.join(STATUSES)}.")
        with self.db.transaction():
            appt = self._get(appointment_id)
            self.db.execute("UPDATE appointments SET status=? WHERE appointment_id=?",
                            (status, appointment_id))
            if status in ("Cancelled", "Completed", "Missed"):
                self.db.execute("UPDATE reminders SET status='Cancelled' "
                                "WHERE appointment_id=? AND status='Pending'", (appointment_id,))
            self.audit.log(user.user_id, "appointment", appointment_id, "STATUS",
                           old={"status": appt["status"]}, new={"status": status})

    def list(self, user: User, patient_id: str | None = None, day: str | None = None) -> list[dict]:
        user.require("appointment.view")
        sql = ("SELECT a.*, p.first_name || ' ' || p.last_name AS patient, u.full_name AS specialist, "
               "s.name AS department FROM appointments a "
               "JOIN patients p ON p.patient_id=a.patient_id "
               "JOIN specialists sp ON sp.specialist_id=a.specialist_id "
               "JOIN users u ON u.user_id=sp.user_id "
               "JOIN specialties s ON s.specialty_id=a.specialty_id WHERE 1=1")
        params: list = []
        if user.is_specialist:                         # specialists see only their own agenda
            sql += " AND a.specialist_id=?"
            params.append(user.specialist_id)
        if patient_id:
            sql += " AND a.patient_id=?"
            params.append(patient_id)
        if day:
            sql += " AND substr(a.start_time,1,10)=?"
            params.append(day)
        sql += " ORDER BY a.start_time"
        return [dict(r) for r in self.db.all(sql, tuple(params))]


# --------------------------------------------------------------------------
class ReminderService:
    def __init__(self, db: Database, audit: AuditService, notifier: Notifier):
        self.db = db
        self.audit = audit
        self.notifier = notifier

    def send_due(self, user: User | None = None, max_attempts: int = 3) -> dict:
        """Send all pending reminders that are due. Records status and retries on failure."""
        if user is not None:
            user.require("reminder.manage")
        now = to_iso(self.db.clock.now())
        counts = {"sent": 0, "failed": 0, "retry": 0, "cancelled": 0}
        due = self.db.all(
            "SELECT r.*, a.status AS appt_status, a.start_time, a.appt_type, "
            "p.first_name || ' ' || p.last_name AS patient, p.email, p.phone, u.full_name AS specialist "
            "FROM reminders r JOIN appointments a ON a.appointment_id=r.appointment_id "
            "JOIN patients p ON p.patient_id=a.patient_id "
            "JOIN specialists sp ON sp.specialist_id=a.specialist_id "
            "JOIN users u ON u.user_id=sp.user_id "
            "WHERE r.status='Pending' AND r.due_at <= ? ORDER BY r.reminder_id", (now,))
        for r in due:
            rid = r["reminder_id"]
            with self.db.transaction():
                if r["appt_status"] not in ("Pending", "Confirmed"):
                    self.db.execute("UPDATE reminders SET status='Cancelled' WHERE reminder_id=?", (rid,))
                    counts["cancelled"] += 1
                    continue
                recipient = r["email"] if r["channel"] == "EMAIL" else r["phone"]
                subject = f"Appointment reminder: {r['appt_type']}"
                body = (f"Dear {r['patient']}, this is a reminder of your {r['appt_type']} with "
                        f"{r['specialist']} on {r['start_time'][:16]}.")
                try:
                    if not recipient:
                        raise NotificationError(f"Patient has no {r['channel'].lower()} contact.")
                    self.notifier.send(r["channel"], recipient, subject, body)
                except NotificationError as exc:
                    attempts = r["attempts"] + 1
                    status = "Failed" if attempts >= max_attempts else "Pending"
                    self.db.execute("UPDATE reminders SET attempts=?, status=?, last_error=? WHERE reminder_id=?",
                                    (attempts, status, str(exc), rid))
                    counts["failed" if status == "Failed" else "retry"] += 1
                else:
                    self.db.execute("UPDATE reminders SET status='Sent', attempts=attempts+1, sent_at=? "
                                    "WHERE reminder_id=?", (now, rid))
                    self.audit.log(user.user_id if user else None, "appointment",
                                   r["appointment_id"], "REMINDER_SENT", new={"channel": r["channel"]})
                    counts["sent"] += 1
        return counts

    def for_appointment(self, appointment_id: str) -> list[dict]:
        return [dict(r) for r in self.db.all(
            "SELECT * FROM reminders WHERE appointment_id=? ORDER BY reminder_id", (appointment_id,))]
