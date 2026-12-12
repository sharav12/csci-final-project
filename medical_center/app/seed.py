"""Sample data covering two specialties (plus one extra) and multiple cases for one patient.

The numbers reproduce the brief's appendices: John Smith has a dental case (estimate 200,
actual 180) and a podiatry case (estimate 140, actual 120); budget 500; paid 250;
outstanding 50; specialist payments 108 + 72 = 180 at a 60% rule.

All data is fictional. Passwords below are for demonstration only.
"""
from __future__ import annotations

from datetime import timedelta

from .context import ServiceHub
from .models import User

DEMO_PASSWORD = "Medical2026"

CREDENTIALS = [
    ("sysadmin", "System Administrator", "SYSADMIN"),
    ("reception", "Rita Reception", "RECEPTIONIST"),
    ("dr.brown", "Dr. Michael Brown", "DENTIST"),
    ("dr.wilson", "Dr. Sarah Wilson", "PODIATRIST"),
    ("dr.green", "Dr. Emma Green", "OTHER_SPECIALIST"),
    ("finance", "Frank Finance", "FINANCE"),
]


def is_seeded(hub: ServiceHub) -> bool:
    return hub.db.one("SELECT 1 FROM users LIMIT 1") is not None


def seed(hub: ServiceHub) -> dict[str, str]:
    """Create demo data. Does nothing (returns {}) if the database already has users."""
    if is_seeded(hub):
        return {}
    db = hub.db
    # bootstrap: the very first administrator is inserted directly (nobody can create it yet)
    from .security import hash_password
    with db.transaction():
        db.execute("INSERT INTO users (username, full_name, role, password_hash) VALUES (?,?,?,?)",
                   ("sysadmin", "System Administrator", "SYSADMIN", hash_password(DEMO_PASSWORD)))
        for code, name, desc, key in (
                ("DEN", "Dentistry", "Dental care", "DENTAL"),
                ("POD", "Podiatry", "Foot and lower-limb care", "PODIATRY"),
                ("GEN", "General Medicine", "General specialist consultations", "GENERAL")):
            db.execute("INSERT INTO specialties (code, name, description, template_key) VALUES (?,?,?,?)",
                       (code, name, desc, key))
    admin = hub.auth.login("sysadmin", DEMO_PASSWORD)
    spec_id = {r["code"]: r["specialty_id"] for r in hub.auth.list_specialties()}
    for username, full, role in CREDENTIALS[1:]:
        sid = {"DENTIST": spec_id["DEN"], "PODIATRIST": spec_id["POD"],
               "OTHER_SPECIALIST": spec_id["GEN"]}.get(role)
        hub.auth.create_user(admin, username, full, role, DEMO_PASSWORD, specialty_id=sid,
                             rule_type="PERCENTAGE", rule_value=60)

    reception = hub.auth.login("reception", DEMO_PASSWORD)
    brown = hub.auth.login("dr.brown", DEMO_PASSWORD)
    wilson = hub.auth.login("dr.wilson", DEMO_PASSWORD)
    finance = hub.auth.login("finance", DEMO_PASSWORD)

    # ---- patients ---------------------------------------------------------
    john = hub.patients.create(reception, {
        "first_name": "John", "last_name": "Smith", "dob": "1985-05-15", "phone": "+34 600 000 000",
        "email": "john@example.com", "address": "Madrid, Spain", "emergency_contact": "Jane Smith",
        "medical_notes": "No known allergies (sample)."})
    mary = hub.patients.create(reception, {
        "first_name": "Mary", "last_name": "Jones", "dob": "1979-02-03", "phone": "+34 600 111 222",
        "email": "mary@example.com", "address": "Madrid, Spain", "emergency_contact": "Tom Jones"})
    hub.patients.create(reception, {
        "first_name": "Peter", "last_name": "White", "dob": "1990-11-30", "phone": "+34 600 333 444",
        "email": "peter@example.com", "address": "Getafe, Spain", "emergency_contact": "Anna White"})

    # ---- appointments (relative to today so they are always in the future) -------
    now = db.clock.now()
    day = (now + timedelta(days=3)).replace(hour=10, minute=30, second=0)
    sp = {s["full_name"]: s["specialist_id"] for s in hub.auth.list_specialists()}
    hub.appointments.schedule(reception, john, sp["Dr. Michael Brown"], day, 45, "Initial consultation")
    hub.appointments.schedule(reception, john, sp["Dr. Sarah Wilson"], day + timedelta(days=2), 45,
                              "Initial assessment", reminder_offset_min=1440)
    hub.appointments.schedule(reception, mary, sp["Dr. Sarah Wilson"], day, 30, "Follow-up",
                              channel="MESSAGE")

    # ---- John's budget and the two cases of the brief's scenario --------------
    hub.finance.set_budget(reception, john, 500, "Initial patient budget")

    hub.locks.acquire(brown, john)
    den = hub.cases.create_case(brown, john, "Dental caries (illustrative)")
    hub.cases.add_clinical_record(brown, den, {
        "affected_teeth": "16, 17", "treatment_type": "Restoration", "anesthesia": "Yes",
        "dental_notes": "Two cavities detected (sample note)."}, "Two restoration procedures proposed.")
    den_plan, _ = hub.cases.add_treatment_plan(
        brown, den, ["Examination / X-ray", "Restoration", "Follow-up"], 3, 200)
    hub.locks.release(brown, john)

    hub.locks.acquire(wilson, john)
    pod = hub.cases.create_case(wilson, john, "Plantar fasciitis (illustrative)")
    hub.cases.add_clinical_record(wilson, pod, {
        "affected_area": "Right foot", "treatment_type": "Physical therapy", "pain_level": 6,
        "gait_notes": "Heel pain during walking (sample note)."}, "Three sessions proposed.")
    pod_plan, _ = hub.cases.add_treatment_plan(
        wilson, pod, ["Initial assessment", "Therapy", "Follow-up"], 3, 140)
    hub.locks.release(wilson, john)

    hub.cases.approve_plan(reception, den_plan, True)
    hub.cases.approve_plan(reception, pod_plan, True)

    hub.locks.acquire(brown, john)
    hub.finance.record_actual_cost(brown, den, 180, "Treatment completed")
    hub.cases.complete_case(brown, den, "One restoration needed less material than estimated.")
    hub.locks.release(brown, john)
    hub.locks.acquire(wilson, john)
    hub.finance.record_actual_cost(wilson, pod, 120, "Two sessions were sufficient")
    hub.cases.complete_case(wilson, pod, "Patient improved after two sessions instead of three.")
    hub.locks.release(wilson, john)

    hub.finance.audit_case(finance, den, True, "Costs verified")
    hub.finance.audit_case(finance, pod, True, "Costs verified")
    hub.finance.record_invoice(finance, den, 180, "INV-001")
    hub.finance.record_invoice(finance, pod, 120, "INV-002")
    hub.finance.record_payment(finance, den, 180, "PAY-001")
    hub.finance.record_payment(finance, pod, 70, "PAY-002")      # 50 still outstanding
    hub.payments.calculate(finance, den)                         # 60% of 180 = 108
    hub.payments.calculate(finance, pod)                         # 60% of 120 = 72

    # ---- Mary: an open case waiting for estimate approval ---------------------------
    hub.locks.acquire(wilson, mary)
    pod2 = hub.cases.create_case(wilson, mary, "Ingrown toenail (illustrative)")
    hub.cases.add_clinical_record(wilson, pod2, {
        "affected_area": "Left foot", "treatment_type": "Nail care", "pain_level": 3})
    hub.cases.add_treatment_plan(wilson, pod2, ["Nail correction"], 1, 90)
    hub.locks.release(wilson, mary)
    hub.finance.set_budget(reception, mary, 200, "Initial patient budget")

    return {u: DEMO_PASSWORD for u, _, _ in CREDENTIALS}
