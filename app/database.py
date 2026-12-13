"""SQLite access layer: schema, connection and transactions."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .clock import Clock
from .exceptions import ValidationError

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL UNIQUE,
    full_name     TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN
                   ('RECEPTIONIST','DENTIST','PODIATRIST','OTHER_SPECIALIST','FINANCE','SYSADMIN')),
    password_hash TEXT NOT NULL,
    active        INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0,1))
);

CREATE TABLE IF NOT EXISTS specialties (
    specialty_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    code          TEXT NOT NULL UNIQUE,
    name          TEXT NOT NULL UNIQUE,
    description   TEXT NOT NULL DEFAULT '',
    template_key  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS specialists (
    specialist_id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL UNIQUE REFERENCES users(user_id),
    specialty_id  INTEGER NOT NULL REFERENCES specialties(specialty_id),
    title         TEXT NOT NULL DEFAULT '',
    rule_type     TEXT NOT NULL DEFAULT 'PERCENTAGE' CHECK (rule_type IN ('PERCENTAGE','FIXED_FEE')),
    rule_value    REAL NOT NULL DEFAULT 60 CHECK (rule_value >= 0)
);

CREATE TABLE IF NOT EXISTS patients (
    patient_id        TEXT PRIMARY KEY,
    first_name        TEXT NOT NULL,
    last_name         TEXT NOT NULL,
    dob               TEXT NOT NULL,
    phone             TEXT NOT NULL DEFAULT '',
    email             TEXT NOT NULL DEFAULT '',
    address           TEXT NOT NULL DEFAULT '',
    emergency_contact TEXT NOT NULL DEFAULT '',
    medical_notes     TEXT NOT NULL DEFAULT '',
    registered_on     TEXT NOT NULL,
    version           INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS cases (
    case_id       TEXT PRIMARY KEY,
    patient_id    TEXT NOT NULL REFERENCES patients(patient_id),
    specialty_id  INTEGER NOT NULL REFERENCES specialties(specialty_id),
    specialist_id INTEGER NOT NULL REFERENCES specialists(specialist_id),
    diagnosis     TEXT NOT NULL DEFAULT '',
    status        TEXT NOT NULL DEFAULT 'Open' CHECK (status IN ('Open','Completed')),
    audit_status  TEXT NOT NULL DEFAULT 'Pending' CHECK (audit_status IN ('Pending','Approved','Rejected')),
    opened_on     TEXT NOT NULL,
    completed_on  TEXT,
    variance_note TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS clinical_records (
    record_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id       TEXT NOT NULL REFERENCES cases(case_id),
    kind          TEXT NOT NULL DEFAULT 'FORM' CHECK (kind IN ('FORM','PROGRESS')),
    data          TEXT NOT NULL DEFAULT '{}',
    observations  TEXT NOT NULL DEFAULT '',
    created_by    INTEGER NOT NULL REFERENCES users(user_id),
    created_on    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS treatment_plans (
    plan_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id         TEXT NOT NULL REFERENCES cases(case_id),
    procedures      TEXT NOT NULL,
    procedure_count INTEGER NOT NULL CHECK (procedure_count >= 1),
    sessions        INTEGER NOT NULL DEFAULT 1 CHECK (sessions >= 1),
    estimated_cost  REAL NOT NULL CHECK (estimated_cost >= 0),
    approval_status TEXT NOT NULL DEFAULT 'Pending' CHECK (approval_status IN ('Pending','Approved','Rejected')),
    approved_by     INTEGER REFERENCES users(user_id),
    approved_on     TEXT,
    created_on      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS attachments (
    attachment_id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id       TEXT NOT NULL REFERENCES cases(case_id),
    patient_id    TEXT NOT NULL REFERENCES patients(patient_id),
    file_path     TEXT NOT NULL,
    file_type     TEXT NOT NULL,
    description   TEXT NOT NULL DEFAULT '',
    uploaded_by   INTEGER NOT NULL REFERENCES users(user_id),
    uploaded_on   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS appointments (
    appointment_id TEXT PRIMARY KEY,
    patient_id     TEXT NOT NULL REFERENCES patients(patient_id),
    specialist_id  INTEGER NOT NULL REFERENCES specialists(specialist_id),
    specialty_id   INTEGER NOT NULL REFERENCES specialties(specialty_id),
    start_time     TEXT NOT NULL,
    duration_min   INTEGER NOT NULL CHECK (duration_min BETWEEN 5 AND 480),
    appt_type      TEXT NOT NULL,
    status         TEXT NOT NULL DEFAULT 'Pending'
                   CHECK (status IN ('Pending','Confirmed','Completed','Cancelled','Missed')),
    room           TEXT
);

CREATE TABLE IF NOT EXISTS reminders (
    reminder_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    appointment_id TEXT NOT NULL REFERENCES appointments(appointment_id),
    due_at         TEXT NOT NULL,
    channel        TEXT NOT NULL CHECK (channel IN ('EMAIL','MESSAGE')),
    status         TEXT NOT NULL DEFAULT 'Pending' CHECK (status IN ('Pending','Sent','Failed','Cancelled')),
    attempts       INTEGER NOT NULL DEFAULT 0,
    last_error     TEXT NOT NULL DEFAULT '',
    sent_at        TEXT
);

CREATE TABLE IF NOT EXISTS budgets (
    budget_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id      TEXT NOT NULL REFERENCES patients(patient_id),
    approved_amount REAL NOT NULL CHECK (approved_amount >= 0),
    effective_from  TEXT NOT NULL,
    approved_by     INTEGER NOT NULL REFERENCES users(user_id),
    note            TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS financial_transactions (
    txn_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id    TEXT NOT NULL REFERENCES cases(case_id),
    patient_id TEXT NOT NULL REFERENCES patients(patient_id),
    type       TEXT NOT NULL CHECK (type IN ('ACTUAL_COST','INVOICE','PAYMENT')),
    amount     REAL NOT NULL CHECK (amount > 0),
    txn_date   TEXT NOT NULL,
    reference  TEXT NOT NULL DEFAULT '',
    note       TEXT NOT NULL DEFAULT '',
    created_by INTEGER NOT NULL REFERENCES users(user_id)
);

CREATE TABLE IF NOT EXISTS specialist_payments (
    payment_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    specialist_id INTEGER NOT NULL REFERENCES specialists(specialist_id),
    case_id       TEXT NOT NULL UNIQUE REFERENCES cases(case_id),
    basis_amount  REAL NOT NULL CHECK (basis_amount >= 0),
    rule_type     TEXT NOT NULL CHECK (rule_type IN ('PERCENTAGE','FIXED_FEE')),
    rate          REAL NOT NULL CHECK (rate >= 0),
    amount        REAL NOT NULL CHECK (amount >= 0),
    status        TEXT NOT NULL DEFAULT 'Pending' CHECK (status IN ('Pending','Paid')),
    calculated_on TEXT NOT NULL,
    approver_id   INTEGER NOT NULL REFERENCES users(user_id),
    reference     TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS audit_log (
    audit_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id   INTEGER REFERENCES users(user_id),
    entity    TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    action    TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT,
    ts        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS record_locks (
    patient_id TEXT PRIMARY KEY REFERENCES patients(patient_id),
    locked_by  INTEGER NOT NULL REFERENCES users(user_id),
    lock_start TEXT NOT NULL,
    expiry     TEXT NOT NULL,
    status     TEXT NOT NULL CHECK (status IN ('ACTIVE','RELEASED','EXPIRED'))
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_cases_patient ON cases(patient_id);
CREATE INDEX IF NOT EXISTS idx_appt_specialist ON appointments(specialist_id, start_time);
CREATE INDEX IF NOT EXISTS idx_txn_case ON financial_transactions(case_id, type);
CREATE INDEX IF NOT EXISTS idx_audit_entity ON audit_log(entity, entity_id);
"""


class Database:
    """Thin wrapper around one sqlite3 connection.

    * foreign keys are enforced;
    * transaction() starts BEGIN IMMEDIATE (write lock) and supports nesting,
      which is what makes the record lock safe between processes;
    * sqlite3.IntegrityError is translated into ValidationError.
    """

    def __init__(self, path: str | Path = ":memory:", clock: Clock | None = None):
        self.path = str(path)
        self.clock = clock or Clock()
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        if self.path != ":memory:":
            self._conn.execute("PRAGMA journal_mode = WAL")
        self._depth = 0
        self.init_schema()

    def init_schema(self) -> None:
        self._conn.executescript(SCHEMA)

    # ---- query helpers -------------------------------------------------
    def execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        try:
            return self._conn.execute(sql, params)
        except sqlite3.IntegrityError as exc:
            raise ValidationError(f"Data rule violated: {exc}") from exc

    def one(self, sql: str, params: tuple = ()):
        return self.execute(sql, params).fetchone()

    def all(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        return self.execute(sql, params).fetchall()

    # ---- transactions --------------------------------------------------
    @contextmanager
    def transaction(self):
        if self._depth == 0:
            self._conn.execute("BEGIN IMMEDIATE")
        self._depth += 1
        try:
            yield self
        except BaseException:
            self._depth -= 1
            if self._depth == 0:
                self._conn.execute("ROLLBACK")
            raise
        else:
            self._depth -= 1
            if self._depth == 0:
                self._conn.execute("COMMIT")

    def close(self) -> None:
        self._conn.close()
