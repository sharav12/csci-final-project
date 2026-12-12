import csv
from datetime import datetime

import pytest

from app.exceptions import (ConflictError, FileOperationError, NotFoundError, PermissionDeniedError,
                            ValidationError)
from app.services.appointments import MockNotifier

T = datetime(2026, 11, 20, 10, 30)


def sid(hub, name):
    return next(s["specialist_id"] for s in hub.auth.list_specialists() if s["full_name"] == name)


# ---------------------------------------------------------------- appointments
def test_schedule_creates_reminder(hub, users, new_patient):
    a = hub.appointments.schedule(users["reception"], new_patient, sid(hub, "Dr. Emma Green"), T, 30, "Consultation")
    r = hub.reminders.for_appointment(a)[0]
    assert r["due_at"] == "2026-11-19 10:30:00" and r["status"] == "Pending"   # 24 h before


def test_specialist_double_booking_is_rejected(hub, users, new_patient):
    green = sid(hub, "Dr. Emma Green")
    hub.appointments.schedule(users["reception"], new_patient, green, T, 60, "A")
    with pytest.raises(ConflictError):
        hub.appointments.schedule(users["reception"], "PAT-0002", green, datetime(2026, 11, 20, 11, 0), 30, "B")
    hub.appointments.schedule(users["reception"], "PAT-0002", green, datetime(2026, 11, 20, 11, 30), 30, "C")  # back-to-back ok


def test_room_conflict(hub, users, new_patient):
    hub.appointments.schedule(users["reception"], new_patient, sid(hub, "Dr. Emma Green"), T, 60, "A", room="R1")
    with pytest.raises(ConflictError):
        hub.appointments.schedule(users["reception"], "PAT-0002", sid(hub, "Dr. Sarah Wilson"),
                                  datetime(2026, 11, 20, 10, 45), 30, "B", room="R1")


@pytest.mark.parametrize("kw", [
    {"duration_min": 1}, {"duration_min": 999}, {"appt_type": " "}, {"channel": "FAX"},
    {"start": datetime(2020, 1, 1)}, {"reminder_offset_min": -5}])
def test_schedule_validation(hub, users, new_patient, kw):
    args = dict(start=T, duration_min=30, appt_type="X", channel="EMAIL", reminder_offset_min=60)
    args.update(kw)
    with pytest.raises(ValidationError):
        hub.appointments.schedule(users["reception"], new_patient, sid(hub, "Dr. Emma Green"),
                                  args["start"], args["duration_min"], args["appt_type"],
                                  args["reminder_offset_min"], args["channel"])


def test_unknown_patient_and_permissions(hub, users):
    with pytest.raises(NotFoundError):
        hub.appointments.schedule(users["reception"], "PAT-9999", sid(hub, "Dr. Emma Green"), T, 30, "X")
    with pytest.raises(PermissionDeniedError):
        hub.appointments.schedule(users["dr.brown"], "PAT-0001", sid(hub, "Dr. Emma Green"), T, 30, "X")


def test_reschedule_and_cancel(hub, users, new_patient):
    g = sid(hub, "Dr. Emma Green")
    a = hub.appointments.schedule(users["reception"], new_patient, g, T, 30, "A")
    hub.appointments.reschedule(users["reception"], a, datetime(2026, 11, 21, 9, 0))
    assert hub.reminders.for_appointment(a)[0]["due_at"] == "2026-11-20 09:00:00"     # moved with the visit
    hub.appointments.cancel(users["reception"], a)
    assert hub.reminders.for_appointment(a)[0]["status"] == "Cancelled"
    with pytest.raises(ValidationError):
        hub.appointments.reschedule(users["reception"], a, datetime(2026, 11, 22, 9, 0))


def test_specialist_sees_only_own_agenda(hub, users):
    rows = hub.appointments.list(users["dr.brown"])
    assert rows and all(r["specialist"] == "Dr. Michael Brown" for r in rows)
    assert len(hub.appointments.list(users["reception"])) == 3


# ---------------------------------------------------------------- reminders
def test_due_reminders_are_sent_once(hub, users, clock, notifier):
    assert hub.reminders.send_due()["sent"] == 0                     # nothing due yet
    clock.advance(days=3)                                            # seeded visits are ~3 days ahead
    counts = hub.reminders.send_due(users["reception"])
    assert counts["sent"] >= 2 and len(notifier.outbox) == counts["sent"]
    assert hub.reminders.send_due()["sent"] == 0                     # not re-sent
    assert any(m["channel"] == "MESSAGE" for m in notifier.outbox)


def test_failed_reminder_retries_then_fails(tmp_path, clock):
    from app.context import ServiceHub
    from app.seed import seed
    n = MockNotifier(fail_times=99)
    h = ServiceHub(db_path=tmp_path / "r.db", attachments_dir=tmp_path / "a", clock=clock, notifier=n)
    seed(h)
    clock.advance(days=3)
    assert h.reminders.send_due()["retry"] >= 1
    h.reminders.send_due()
    final = h.reminders.send_due()
    assert final["failed"] >= 1
    due = h.db.all("SELECT status FROM reminders WHERE due_at <= ?", (str(clock.now()),))
    assert due and {r["status"] for r in due} == {"Failed"}          # reminders not yet due stay Pending
    h.close()


def test_reminder_skipped_for_cancelled_appointment(hub, users, clock, notifier):
    appts = hub.appointments.list(users["reception"], "PAT-0002")
    hub.db.execute("UPDATE appointments SET status='Cancelled' WHERE appointment_id=?",
                   (appts[0]["appointment_id"],))
    clock.advance(days=3)
    assert hub.reminders.send_due()["cancelled"] == 1


def test_reminder_needs_contact_details(hub, users, clock, notifier):
    p = hub.patients.create(users["reception"], {"first_name": "No", "last_name": "Email", "dob": "1980-01-01"})
    hub.appointments.schedule(users["reception"], p, sid(hub, "Dr. Emma Green"), T, 30, "X")
    clock.advance(days=4)
    hub.reminders.send_due()
    err = hub.db.one("SELECT last_error FROM reminders WHERE appointment_id LIKE 'APT-%' ORDER BY reminder_id DESC")
    assert "no email contact" in err["last_error"]


# ---------------------------------------------------------------- file I/O
def test_export_reports_csv(hub, users, tmp_path):
    out = hub.reports.export_patient_summary(users["finance"], "PAT-0001", tmp_path / "out" / "john.csv")
    rows = list(csv.reader(out.open(encoding="utf-8")))
    assert rows[0][0] == "case_id" and ["TOTAL", "", "", "340.00", "300.00", "-40.00", "300.00", "250.00", "50.00"] in rows
    pay = hub.reports.export_payments(users["finance"], tmp_path / "pay.csv")
    assert "180.0" in pay.read_text()
    hub.reports.export_cases(users["reception"], tmp_path / "cases.csv")
    hub.reports.export_appointments(users["reception"], tmp_path / "appts.csv")
    with pytest.raises(PermissionDeniedError):
        hub.reports.export_cases(users["dr.brown"], tmp_path / "x.csv")


def test_import_patients_reports_bad_rows(hub, users, tmp_path):
    f = tmp_path / "patients.csv"
    f.write_text("first_name,last_name,dob,phone,email\n"
                 "Ada,Lovelace,1990-12-10,+34 600 000 001,ada@example.com\n"
                 ",NoName,1990-01-01,,\n"
                 "Bad,Date,31-31-2000,,\n"
                 "John,Smith,1985-05-15,,\n", encoding="utf-8")
    res = hub.reports.import_patients(users["reception"], f)
    assert len(res.created) == 1 and len(res.errors) == 3
    assert "Line 3" in res.errors[0] and "already exists" in res.errors[2]


def test_import_rejects_missing_columns_and_files(hub, users, tmp_path):
    f = tmp_path / "bad.csv"; f.write_text("a,b\n1,2\n")
    with pytest.raises(FileOperationError):
        hub.reports.import_patients(users["reception"], f)
    with pytest.raises(FileOperationError):
        hub.reports.import_patients(users["reception"], tmp_path / "nope.csv")
    with pytest.raises(PermissionDeniedError):
        hub.reports.import_patients(users["finance"], f)


def test_data_persists_across_sessions(tmp_path, clock):
    from app.context import ServiceHub
    from app.seed import DEMO_PASSWORD, seed
    h = ServiceHub(db_path=tmp_path / "p.db", attachments_dir=tmp_path / "a", clock=clock)
    seed(h); h.close()
    h2 = ServiceHub(db_path=tmp_path / "p.db", attachments_dir=tmp_path / "a", clock=clock)
    assert seed(h2) == {}                                         # already seeded, no duplicates
    fin = h2.auth.login("finance", DEMO_PASSWORD)
    assert h2.finance.patient_summary(fin, "PAT-0001")["paid"] == 250
    h2.close()


def test_database_constraints_block_bad_data(hub):
    with pytest.raises(ValidationError):
        hub.db.execute("INSERT INTO financial_transactions (case_id, patient_id, type, amount, txn_date, created_by) "
                       "VALUES ('DEN-001','PAT-0001','ACTUAL_COST',-5,'2026-01-01',1)")
    with pytest.raises(ValidationError):
        hub.db.execute("INSERT INTO cases (case_id, patient_id, specialty_id, specialist_id, opened_on) "
                       "VALUES ('X-1','PAT-NOPE',1,1,'2026-01-01')")


def test_failed_operation_rolls_back(hub, users):
    before = hub.db.one("SELECT COUNT(*) AS n FROM patients")["n"]
    with pytest.raises(ValidationError):
        with hub.db.transaction():
            hub.db.execute("INSERT INTO patients (patient_id, first_name, last_name, dob, registered_on) "
                           "VALUES ('PAT-8888','A','B','2000-01-01','2026-01-01')")
            raise ValidationError("boom")
    assert hub.db.one("SELECT COUNT(*) AS n FROM patients")["n"] == before
