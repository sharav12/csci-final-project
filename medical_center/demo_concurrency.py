"""Command-line demonstration of concurrent-edit protection (brief section 4.6 / Appendix G).

Two separate application instances (two database connections, as if two doctors used two
computers) work on the same database file. Run:   python demo_concurrency.py
"""
import tempfile
from datetime import datetime
from pathlib import Path

from app.clock import FixedClock
from app.context import ServiceHub
from app.exceptions import ConflictError, LockLostError, RecordLockedError
from app.seed import DEMO_PASSWORD, seed


def step(text):
    print(f"\n--- {text}")


with tempfile.TemporaryDirectory() as tmp:
    clock = FixedClock(datetime(2026, 11, 20, 10, 30))
    db_file = Path(tmp) / "demo.db"
    app_a = ServiceHub(db_path=db_file, attachments_dir=Path(tmp) / "att", clock=clock)
    seed(app_a)
    app_b = ServiceHub(db_path=db_file, attachments_dir=Path(tmp) / "att", clock=clock)

    brown = app_a.auth.login("dr.brown", DEMO_PASSWORD)     # computer A
    wilson = app_b.auth.login("dr.wilson", DEMO_PASSWORD)   # computer B
    patient = "PAT-0003"                                    # Peter White

    step("10:30  Dr. Brown opens the record for editing")
    lock = app_a.locks.acquire(brown, patient)
    print(f"Lock granted to {lock.holder_name}, expires {lock.expiry:%H:%M}")

    step("10:31  Dr. Wilson tries to edit the same record")
    try:
        app_b.locks.acquire(wilson, patient)
    except RecordLockedError as exc:
        print("BLOCKED ->", exc)

    step("Dr. Wilson may still VIEW the record read-only (design decision)")
    print(app_b.patients.get(wilson, patient)["first_name"], "- read-only view works")

    step("Dr. Wilson tries to save a change without the lock")
    try:
        app_b.patients.update(wilson, patient, {"address": "Hacked"}, 1)
    except LockLostError as exc:
        print("REJECTED ->", exc)

    step("Dr. Brown saves a change, then closes the record")
    app_a.patients.update(brown, patient, {"address": "Getafe, Madrid"}, 1)
    app_a.locks.release(brown, patient)
    print("Lock released")

    step("Dr. Wilson now opens the record and edits it")
    app_b.locks.acquire(wilson, patient)
    try:
        app_b.patients.update(wilson, patient, {"phone": "+34 600 999 888"}, 1)   # stale copy (version 1)
    except ConflictError as exc:
        print("STALE COPY REJECTED ->", exc)
    fresh = app_b.patients.get(wilson, patient)
    app_b.patients.update(wilson, patient, {"phone": "+34 600 999 888"}, fresh["version"])
    print("Saved with the latest version; Dr. Brown's address change was preserved:",
          app_b.patients.get(wilson, patient)["address"])

    step("Abandoned session: Dr. Wilson 'crashes' and 20 minutes pass")
    clock.advance(minutes=20)
    print("Lock still active?", app_a.locks.current(patient) is not None)
    app_a.locks.acquire(brown, patient)
    print("Dr. Brown could take the record over after the lease expired")
    app_a.close(); app_b.close()
