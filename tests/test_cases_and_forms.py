import pytest

from app.exceptions import (FileOperationError, LockLostError, PermissionDeniedError,
                            ValidationError)
from app.forms import DentalForm, PodiatryForm, get_form


# ---------------------------------------------------------------- forms
def test_dental_form_validation():
    f = DentalForm()
    ok = f.validate({"affected_teeth": "16 17", "treatment_type": "Restoration", "anesthesia": "Yes"})
    assert ok["affected_teeth"] == "16, 17"
    with pytest.raises(ValidationError):
        f.validate({"affected_teeth": "99", "treatment_type": "Restoration", "anesthesia": "Yes"})
    with pytest.raises(ValidationError):
        f.validate({"affected_teeth": "16", "treatment_type": "Magic", "anesthesia": "Yes"})
    with pytest.raises(ValidationError):
        f.validate({"affected_teeth": "16", "treatment_type": "Cleaning", "anesthesia": "Yes", "extra": 1})


def test_podiatry_form_is_different_from_dental():
    assert {f.name for f in PodiatryForm().fields()} != {f.name for f in DentalForm().fields()}
    with pytest.raises(ValidationError):
        PodiatryForm().validate({"affected_area": "Left foot", "treatment_type": "Assessment", "pain_level": 11})
    assert get_form("PODIATRY").validate(
        {"affected_area": "Left foot", "treatment_type": "Assessment", "pain_level": "4"})["pain_level"] == 4.0
    with pytest.raises(ValidationError):
        get_form("NOPE")


# ---------------------------------------------------------------- cases
def test_case_requires_lock(hub, users, new_patient):
    with pytest.raises(LockLostError):
        hub.cases.create_case(users["dr.brown"], new_patient, "x")


def test_case_ids_are_per_specialty(hub, users, new_patient):
    hub.locks.acquire(users["dr.brown"], new_patient)
    assert hub.cases.create_case(users["dr.brown"], new_patient) == "DEN-002"
    hub.locks.release(users["dr.brown"], new_patient)
    hub.locks.acquire(users["dr.wilson"], new_patient)
    assert hub.cases.create_case(users["dr.wilson"], new_patient) == "POD-003"   # POD-002 is Mary's


def test_non_specialist_cannot_open_case(hub, users, new_patient):
    with pytest.raises(PermissionDeniedError):
        hub.cases.create_case(users["reception"], new_patient)


def test_two_specialists_separate_cases_same_patient(hub, users):
    cases = hub.cases.list_cases(users["reception"], "PAT-0001")
    assert {c["case_id"] for c in cases} == {"DEN-001", "POD-001"}
    assert {c["specialty"] for c in cases} == {"Dentistry", "Podiatry"}


def test_specialist_cannot_modify_other_specialists_case(hub, users):
    hub.locks.acquire(users["dr.wilson"], "PAT-0001")
    with pytest.raises(PermissionDeniedError):
        hub.cases.add_progress_note(users["dr.wilson"], "DEN-001", "hello")


def test_clinical_record_uses_specialty_template(hub, users, new_patient):
    hub.locks.acquire(users["dr.wilson"], new_patient)
    cid = hub.cases.create_case(users["dr.wilson"], new_patient)
    with pytest.raises(ValidationError):            # a dental field is not valid for podiatry
        hub.cases.add_clinical_record(users["dr.wilson"], cid, {"affected_teeth": "16"})
    hub.cases.add_clinical_record(users["dr.wilson"], cid, {
        "affected_area": "Right foot", "treatment_type": "Assessment", "pain_level": 5})
    assert hub.cases.get_detail(users["dr.wilson"], cid)["records"][0]["data"]["pain_level"] == 5.0


def test_completed_case_is_read_only(hub, users):
    hub.locks.acquire(users["dr.brown"], "PAT-0001")
    with pytest.raises(ValidationError):
        hub.cases.add_progress_note(users["dr.brown"], "DEN-001", "late note")


def test_treatment_plan_validation(hub, users, new_patient):
    hub.locks.acquire(users["dr.brown"], new_patient)
    cid = hub.cases.create_case(users["dr.brown"], new_patient)
    for procs, sessions, cost in [([], 1, 10), (["x"], 0, 10), (["x"], 1, -5), (["x"], 1, "abc"), (["x"], 1, 0)]:
        with pytest.raises(ValidationError):
            hub.cases.add_treatment_plan(users["dr.brown"], cid, procs, sessions, cost)


def test_estimate_approval_workflow(hub, users):
    pending = hub.cases.pending_plans(users["reception"])
    assert [p["case_id"] for p in pending] == ["POD-002"]
    with pytest.raises(PermissionDeniedError):
        hub.cases.approve_plan(users["dr.wilson"], pending[0]["plan_id"])    # specialists can't approve
    hub.cases.approve_plan(users["reception"], pending[0]["plan_id"], True)
    assert hub.cases.pending_plans(users["reception"]) == []


def test_attachments_copy_and_validate(hub, users, new_patient, tmp_path):
    hub.locks.acquire(users["dr.brown"], new_patient)
    cid = hub.cases.create_case(users["dr.brown"], new_patient)
    img = tmp_path / "xray.png"; img.write_bytes(b"\x89PNG fake")
    aid = hub.cases.add_attachment(users["dr.brown"], cid, img, "X-ray")
    att = hub.cases.get_detail(users["dr.brown"], cid)["attachments"][0]
    assert att["attachment_id"] == aid and att["file_type"] == "png" and att["uploaded_by"] == users["dr.brown"].user_id
    assert (tmp_path / "att" / new_patient / cid).exists()
    exe = tmp_path / "virus.exe"; exe.write_bytes(b"x")
    with pytest.raises(FileOperationError):
        hub.cases.add_attachment(users["dr.brown"], cid, exe)
    with pytest.raises(FileOperationError):
        hub.cases.add_attachment(users["dr.brown"], cid, tmp_path / "missing.png")


def test_complete_requires_actual_cost_and_variance_note(hub, users, new_patient):
    b = users["dr.brown"]
    hub.locks.acquire(b, new_patient)
    cid = hub.cases.create_case(b, new_patient)
    hub.cases.add_treatment_plan(b, cid, ["Filling"], 1, 100)
    with pytest.raises(ValidationError):                    # no actual cost yet
        hub.cases.complete_case(b, cid)
    hub.finance.record_actual_cost(b, cid, 120)
    with pytest.raises(ValidationError):                    # differs from estimate -> explanation needed
        hub.cases.complete_case(b, cid)
    hub.cases.complete_case(b, cid, "Extra material needed")
    assert hub.finance.case_summary(b, cid)["status"] == "Completed"
