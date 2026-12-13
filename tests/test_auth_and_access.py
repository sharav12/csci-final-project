import pytest

from app.exceptions import AuthenticationError, PermissionDeniedError, ValidationError
from app.models import Dentist, FinanceUser, Podiatrist, Receptionist, Specialist, SystemAdmin
from app.seed import DEMO_PASSWORD
from app.security import hash_password, verify_password


def test_password_hash_is_salted_and_verifies():
    h1, h2 = hash_password("Secret123"), hash_password("Secret123")
    assert h1 != h2
    assert verify_password("Secret123", h1)
    assert not verify_password("wrong", h1)
    assert not verify_password("x", "not-a-valid-hash")


def test_login_success_returns_correct_subclass(users):
    assert isinstance(users["dr.brown"], Dentist) and isinstance(users["dr.brown"], Specialist)
    assert isinstance(users["dr.wilson"], Podiatrist)
    assert isinstance(users["reception"], Receptionist)
    assert isinstance(users["finance"], FinanceUser)
    assert isinstance(users["sysadmin"], SystemAdmin)
    assert users["dr.brown"].specialty_code == "DEN"


@pytest.mark.parametrize("user,pw", [("dr.brown", "bad"), ("nobody", DEMO_PASSWORD), ("", "")])
def test_login_failure(hub, user, pw):
    with pytest.raises(AuthenticationError):
        hub.auth.login(user, pw)


def test_disabled_account_cannot_login(hub, users):
    hub.auth.set_active(users["sysadmin"], users["finance"].user_id, False)
    with pytest.raises(AuthenticationError):
        hub.auth.login("finance", DEMO_PASSWORD)


def test_admin_cannot_disable_self(hub, users):
    with pytest.raises(ValidationError):
        hub.auth.set_active(users["sysadmin"], users["sysadmin"].user_id, False)


def test_only_sysadmin_manages_users(hub, users):
    with pytest.raises(PermissionDeniedError):
        hub.auth.create_user(users["reception"], "x", "X", "FINANCE", "Passw0rd1")
    u = hub.auth.create_user(users["sysadmin"], "newfin", "New Fin", "FINANCE", "Passw0rd1")
    assert isinstance(u, FinanceUser)


def test_password_policy_and_duplicate_username(hub, users):
    with pytest.raises(ValidationError):
        hub.auth.create_user(users["sysadmin"], "weak", "Weak", "FINANCE", "short")
    with pytest.raises(ValidationError):
        hub.auth.create_user(users["sysadmin"], "finance", "Dup", "FINANCE", "Passw0rd1")


def test_specialist_requires_specialty(hub, users):
    with pytest.raises(ValidationError):
        hub.auth.create_user(users["sysadmin"], "dr.x", "Dr X", "DENTIST", "Passw0rd1")


def test_role_permissions_matrix(users):
    assert users["reception"].can("patient.create")
    assert not users["reception"].can("clinical.view")        # privacy: no clinical data
    assert users["dr.brown"].can("clinical.view")
    assert not users["dr.brown"].can("payment.calculate")
    assert users["finance"].can("payment.calculate")
    assert not users["finance"].can("clinical.view")
    assert not users["sysadmin"].can("patient.view")          # admin manages accounts, not patients


def test_permission_denied_examples(hub, users):
    with pytest.raises(PermissionDeniedError):
        hub.patients.create(users["finance"], {"first_name": "A", "last_name": "B", "dob": "2000-01-01"})
    with pytest.raises(PermissionDeniedError):
        hub.patients.search(users["sysadmin"], "")
    with pytest.raises(PermissionDeniedError):
        hub.audit.entries(users["reception"])
    assert hub.audit.entries(users["sysadmin"])        # allowed


def test_clinical_data_private_to_responsible_specialist(hub, users):
    case_id = "DEN-001"
    detail = hub.cases.get_detail(users["dr.brown"], case_id)
    assert detail["records"][0]["data"]["affected_teeth"] == "16, 17"
    with pytest.raises(PermissionDeniedError):
        hub.cases.get_detail(users["dr.wilson"], case_id)      # another specialist
    with pytest.raises(PermissionDeniedError):
        hub.cases.get_detail(users["reception"], case_id)      # administration
    listing = hub.cases.list_cases(users["reception"], "PAT-0001")
    assert all(c["diagnosis"] == "" for c in listing)          # diagnosis hidden from admin
    listing = hub.cases.list_cases(users["dr.brown"], "PAT-0001")
    assert [c["diagnosis"] != "" for c in listing] == [True, False]
