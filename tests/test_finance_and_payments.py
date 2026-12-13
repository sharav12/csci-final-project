from decimal import Decimal

import pytest

from app.exceptions import (DuplicatePaymentError, LockLostError, NotEligibleError,
                            PermissionDeniedError, ValidationError)
from app.services.payments import FixedFeeRule, PercentageRule, rule_from_settings

D = Decimal


# ------------------------------------------------- the brief's worked example (Appendices E, F)
def test_patient_financial_summary_matches_brief(hub, users):
    s = hub.finance.patient_summary(users["finance"], "PAT-0001")
    assert s["budget"] == D("500.00")
    assert s["total_estimated"] == D("340.00")
    assert s["total_actual"] == D("300.00")
    assert s["remaining_budget"] == D("200.00")
    assert s["paid"] == D("250.00")
    assert s["outstanding"] == D("50.00")
    den = next(c for c in s["cases"] if c["case_id"] == "DEN-001")
    assert (den["estimate"], den["actual"], den["variance"]) == (D("200.00"), D("180.00"), D("-20.00"))


def test_specialist_payments_match_brief(hub, users):
    pays = {p["case_id"]: p["amount"] for p in hub.payments.list_payments(users["finance"])}
    assert pays == {"DEN-001": 108.0, "POD-001": 72.0}
    assert sum(pays.values()) == 180.0


def test_estimates_and_actuals_are_separate(hub, users):
    s = hub.finance.case_summary(users["finance"], "POD-001")
    assert s["estimate"] == D("140.00") and s["actual"] == D("120.00")


# ------------------------------------------------- budget
def test_budget_requires_permission_and_valid_amount(hub, users):
    with pytest.raises(PermissionDeniedError):
        hub.finance.set_budget(users["dr.brown"], "PAT-0001", 100)
    for bad in (-1, "abc", float("nan")):
        with pytest.raises(ValidationError):
            hub.finance.set_budget(users["reception"], "PAT-0001", bad)
    hub.finance.set_budget(users["reception"], "PAT-0001", 450)
    assert hub.finance.get_budget("PAT-0001") == D("450.00")


def test_budget_change_is_audited_with_old_and_new(hub, users):
    hub.finance.set_budget(users["reception"], "PAT-0001", 450)
    e = hub.audit.entries(users["sysadmin"], "budget", "PAT-0001")[0]
    assert '"500.00"' in e["old_value"] and '"450.00"' in e["new_value"]


def test_warning_when_estimate_exceeds_budget(hub, users, new_patient):
    b = users["dr.brown"]
    hub.finance.set_budget(users["reception"], new_patient, 100)
    hub.locks.acquire(b, new_patient)
    cid = hub.cases.create_case(b, new_patient)
    _, warnings = hub.cases.add_treatment_plan(b, cid, ["Crown"], 2, 250)
    assert warnings and "exceed the approved budget" in warnings[0]


def test_warning_when_actual_exceeds_budget(hub, users, new_patient):
    b = users["dr.brown"]
    hub.finance.set_budget(users["reception"], new_patient, 100)
    hub.locks.acquire(b, new_patient)
    cid = hub.cases.create_case(b, new_patient)
    result = hub.finance.record_actual_cost(b, cid, 150)
    assert any("Actual costs" in w for w in result.warnings)


# ------------------------------------------------- recording costs
def test_actual_cost_needs_lock_and_ownership(hub, users, new_patient):
    b, w = users["dr.brown"], users["dr.wilson"]
    hub.locks.acquire(b, new_patient)
    cid = hub.cases.create_case(b, new_patient)
    hub.locks.release(b, new_patient)
    with pytest.raises(LockLostError):
        hub.finance.record_actual_cost(b, cid, 50)
    hub.locks.acquire(w, new_patient)
    with pytest.raises(PermissionDeniedError):
        hub.finance.record_actual_cost(w, cid, 50)


@pytest.mark.parametrize("amount", [0, -10, "x", None])
def test_actual_cost_rejects_invalid_values(hub, users, new_patient, amount):
    b = users["dr.brown"]
    hub.locks.acquire(b, new_patient)
    cid = hub.cases.create_case(b, new_patient)
    with pytest.raises(ValidationError):
        hub.finance.record_actual_cost(b, cid, amount)


def test_cost_result_reports_variance(hub, users, new_patient):
    b = users["dr.brown"]
    hub.locks.acquire(b, new_patient)
    cid = hub.cases.create_case(b, new_patient)
    hub.cases.add_treatment_plan(b, cid, ["Filling"], 1, 100)
    r = hub.finance.record_actual_cost(b, cid, "130,50")        # decimal comma accepted
    assert r.case_actual_total == D("130.50") and r.variance == D("30.50")


# ------------------------------------------------- invoices / payments
def test_invoice_and_payment_limits(hub, users, new_patient):
    b, f = users["dr.brown"], users["finance"]
    hub.locks.acquire(b, new_patient)
    cid = hub.cases.create_case(b, new_patient)
    hub.finance.record_actual_cost(b, cid, 100)
    with pytest.raises(ValidationError):
        hub.finance.record_invoice(f, cid, 150)               # more than the actual cost
    hub.finance.record_invoice(f, cid, 100, "INV")
    with pytest.raises(ValidationError):
        hub.finance.record_payment(f, cid, 120)               # more than invoiced
    hub.finance.record_payment(f, cid, 40)
    s = hub.finance.case_summary(f, cid)
    assert (s["invoiced"], s["paid"], s["outstanding"]) == (D("100.00"), D("40.00"), D("60.00"))


def test_finance_summary_permissions(hub, users):
    with pytest.raises(PermissionDeniedError):
        hub.finance.patient_summary(users["dr.brown"], "PAT-0001")
    with pytest.raises(PermissionDeniedError):
        hub.finance.case_summary(users["dr.wilson"], "DEN-001")     # not their case
    assert hub.finance.case_summary(users["dr.brown"], "DEN-001")["actual"] == D("180.00")


# ------------------------------------------------- audit + payment eligibility
def _completed_case(hub, users, patient, cost=100, estimate=100):
    b = users["dr.brown"]
    hub.locks.acquire(b, patient)
    cid = hub.cases.create_case(b, patient)
    hub.cases.add_treatment_plan(b, cid, ["Filling"], 1, estimate)
    hub.finance.record_actual_cost(b, cid, cost)
    hub.cases.complete_case(b, cid, "n/a" if cost != estimate else "")
    hub.locks.release(b, patient)
    return cid


def test_payment_only_for_completed_and_approved(hub, users, new_patient):
    b, f = users["dr.brown"], users["finance"]
    hub.locks.acquire(b, new_patient)
    open_case = hub.cases.create_case(b, new_patient)
    hub.finance.record_actual_cost(b, open_case, 100)
    hub.locks.release(b, new_patient)
    with pytest.raises(NotEligibleError):                      # not completed
        hub.payments.calculate(f, open_case)
    done = _completed_case(hub, users, new_patient)
    with pytest.raises(NotEligibleError):                      # completed but not audited
        hub.payments.calculate(f, done)
    hub.finance.audit_case(f, done, False, "Missing invoice")
    with pytest.raises(NotEligibleError):                      # audit rejected
        hub.payments.calculate(f, done)


def test_cannot_audit_open_case(hub, users, new_patient):
    b = users["dr.brown"]
    hub.locks.acquire(b, new_patient)
    cid = hub.cases.create_case(b, new_patient)
    with pytest.raises(NotEligibleError):
        hub.finance.audit_case(users["finance"], cid, True)


def test_payment_calculation_and_duplicate_protection(hub, users, new_patient):
    f = users["finance"]
    cid = _completed_case(hub, users, new_patient, cost=250, estimate=250)
    hub.finance.audit_case(f, cid, True)
    assert cid in [c["case_id"] for c in hub.payments.eligible_cases(f)]
    res = hub.payments.calculate(f, cid)
    assert res["amount"] == D("150.00") and "60%" in res["rule"]
    with pytest.raises(DuplicatePaymentError):
        hub.payments.calculate(f, cid)
    assert cid not in [c["case_id"] for c in hub.payments.eligible_cases(f)]


def test_only_finance_calculates_payments(hub, users):
    for who in ("dr.brown", "reception", "sysadmin"):
        with pytest.raises(PermissionDeniedError):
            hub.payments.calculate(users[who], "DEN-001")


def test_mark_paid_needs_reference(hub, users):
    f = users["finance"]
    pid = hub.payments.list_payments(f)[0]["payment_id"]
    with pytest.raises(ValidationError):
        hub.payments.mark_paid(f, pid, "")
    hub.payments.mark_paid(f, pid, "BANK-123")
    assert hub.payments.list_payments(f)[0]["status"] == "Paid"
    with pytest.raises(ValidationError):
        hub.payments.mark_paid(f, pid, "BANK-124")


def test_payment_rule_is_configurable(hub, users, new_patient):
    f = users["finance"]
    spec_id = users["dr.brown"].specialist_id
    hub.auth.set_payment_rule(users["sysadmin"], spec_id, "FIXED_FEE", 40)
    cid = _completed_case(hub, users, new_patient, cost=100, estimate=100)
    hub.finance.audit_case(f, cid, True)
    assert hub.payments.calculate(f, cid)["amount"] == D("40.00")      # 1 procedure x 40
    with pytest.raises(PermissionDeniedError):
        hub.auth.set_payment_rule(users["finance"], spec_id, "PERCENTAGE", 10)
    with pytest.raises(ValidationError):
        hub.auth.set_payment_rule(users["sysadmin"], spec_id, "PERCENTAGE", 150)


def test_payment_rule_classes():
    assert PercentageRule(60).calculate(D("180"), 3) == D("108.00")
    assert PercentageRule(33.333).calculate(D("100"), 1) == D("33.33")
    assert FixedFeeRule(25).calculate(D("999"), 3) == D("75.00")
    assert isinstance(rule_from_settings("FIXED_FEE", 5), FixedFeeRule)
    with pytest.raises(ValidationError):
        PercentageRule(101)
    with pytest.raises(ValidationError):
        rule_from_settings("BONUS", 1)


def test_financial_changes_are_traceable(hub, users):
    actions = {e["action"] for e in hub.audit.entries(users["sysadmin"], "case", "DEN-001")}
    assert {"ESTIMATE_PROPOSED", "ESTIMATE_APPROVED", "ACTUAL_COST", "COMPLETED", "AUDIT",
            "INVOICE", "PAYMENT_RECEIVED"} <= actions
    pay_actions = {e["action"] for e in hub.audit.entries(users["sysadmin"], "payment")}
    assert "CALCULATED" in pay_actions
