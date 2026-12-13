"""Budgets, estimates vs actual costs, invoices, payments and case audit."""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from ..clock import to_iso
from ..database import Database
from ..exceptions import NotEligibleError, NotFoundError, PermissionDeniedError, ValidationError
from ..models import User
from ..validators import as_money, money_to_float, optional_text, to_money
from .audit import AuditService
from .locking import LockManager

ZERO = Decimal("0.00")


@dataclass
class CostResult:
    txn_id: int
    case_actual_total: Decimal
    case_estimate: Decimal
    variance: Decimal
    warnings: list[str] = field(default_factory=list)


class FinancialService:
    def __init__(self, db: Database, audit: AuditService, locks: LockManager):
        self.db = db
        self.audit = audit
        self.locks = locks

    # ---- helpers ----------------------------------------------------------
    def _case(self, case_id: str):
        row = self.db.one("SELECT * FROM cases WHERE case_id=?", (case_id,))
        if row is None:
            raise NotFoundError(f"Case {case_id} does not exist.")
        return row

    def _sum_txn(self, case_id: str, txn_type: str) -> Decimal:
        row = self.db.one("SELECT COALESCE(SUM(amount),0) AS t FROM financial_transactions "
                          "WHERE case_id=? AND type=?", (case_id, txn_type))
        return as_money(row["t"])

    def case_estimate(self, case_id: str) -> Decimal:
        """Estimated cost = all treatment plans that were not rejected."""
        row = self.db.one("SELECT COALESCE(SUM(estimated_cost),0) AS t FROM treatment_plans "
                          "WHERE case_id=? AND approval_status != 'Rejected'", (case_id,))
        return as_money(row["t"])

    def _patient_sum(self, patient_id: str, txn_type: str) -> Decimal:
        row = self.db.one("SELECT COALESCE(SUM(amount),0) AS t FROM financial_transactions "
                          "WHERE patient_id=? AND type=?", (patient_id, txn_type))
        return as_money(row["t"])

    def patient_estimate(self, patient_id: str) -> Decimal:
        row = self.db.one(
            "SELECT COALESCE(SUM(tp.estimated_cost),0) AS t FROM treatment_plans tp "
            "JOIN cases c ON c.case_id=tp.case_id "
            "WHERE c.patient_id=? AND tp.approval_status != 'Rejected'", (patient_id,))
        return as_money(row["t"])

    # ---- budget -----------------------------------------------------------
    def set_budget(self, user: User, patient_id: str, amount, note: str = "") -> None:
        user.require("budget.manage")
        value = to_money(amount, "Budget", allow_zero=True)
        if not self.db.one("SELECT 1 FROM patients WHERE patient_id=?", (patient_id,)):
            raise NotFoundError(f"Patient {patient_id} does not exist.")
        with self.db.transaction():
            old = self.get_budget(patient_id)
            self.db.execute(
                "INSERT INTO budgets (patient_id, approved_amount, effective_from, approved_by, note) "
                "VALUES (?,?,?,?,?)",
                (patient_id, money_to_float(value), to_iso(self.db.clock.now()), user.user_id,
                 optional_text(note, "Note")))
            self.audit.log(user.user_id, "budget", patient_id, "SET",
                           old={"amount": str(old) if old is not None else None},
                           new={"amount": str(value)})

    def get_budget(self, patient_id: str) -> Decimal | None:
        row = self.db.one("SELECT approved_amount FROM budgets WHERE patient_id=? "
                          "ORDER BY budget_id DESC LIMIT 1", (patient_id,))
        return as_money(row["approved_amount"]) if row else None

    def budget_warnings(self, patient_id: str, extra_estimate: Decimal = ZERO) -> list[str]:
        budget = self.get_budget(patient_id)
        if budget is None:
            return []
        warnings = []
        est = self.patient_estimate(patient_id) + extra_estimate
        act = self._patient_sum(patient_id, "ACTUAL_COST")
        if est > budget:
            warnings.append(f"Estimated costs ({est}) exceed the approved budget ({budget}).")
        if act > budget:
            warnings.append(f"Actual costs ({act}) exceed the approved budget ({budget}).")
        return warnings

    # ---- costs / invoices / payments -----------------------------------------
    def record_actual_cost(self, user: User, case_id: str, amount, note: str = "") -> CostResult:
        user.require("cost.record")
        value = to_money(amount, "Actual cost")
        with self.db.transaction():
            case = self._case(case_id)
            if not user.is_specialist or user.specialist_id != case["specialist_id"]:
                raise PermissionDeniedError("Only the responsible specialist can record costs for this case.")
            if case["status"] != "Open":
                raise ValidationError("This case is completed; costs can no longer be added.")
            self.locks.require(user, case["patient_id"])
            old_total = self._sum_txn(case_id, "ACTUAL_COST")
            cur = self.db.execute(
                "INSERT INTO financial_transactions (case_id, patient_id, type, amount, txn_date, note, created_by) "
                "VALUES (?,?,?,?,?,?,?)",
                (case_id, case["patient_id"], "ACTUAL_COST", money_to_float(value),
                 to_iso(self.db.clock.now()), optional_text(note, "Note"), user.user_id))
            new_total = old_total + value
            estimate = self.case_estimate(case_id)
            self.audit.log(user.user_id, "case", case_id, "ACTUAL_COST",
                           old={"actual_total": str(old_total)}, new={"actual_total": str(new_total)})
            return CostResult(cur.lastrowid, new_total, estimate, new_total - estimate,
                              self.budget_warnings(case["patient_id"]))

    def record_invoice(self, user: User, case_id: str, amount, reference: str = "") -> int:
        user.require("payment.record")
        value = to_money(amount, "Invoice amount")
        with self.db.transaction():
            case = self._case(case_id)
            actual = self._sum_txn(case_id, "ACTUAL_COST")
            invoiced = self._sum_txn(case_id, "INVOICE")
            if invoiced + value > actual:
                raise ValidationError(
                    f"Invoiced total ({invoiced + value}) cannot exceed the actual cost ({actual}).")
            cur = self.db.execute(
                "INSERT INTO financial_transactions (case_id, patient_id, type, amount, txn_date, reference, created_by) "
                "VALUES (?,?,?,?,?,?,?)",
                (case_id, case["patient_id"], "INVOICE", money_to_float(value),
                 to_iso(self.db.clock.now()), optional_text(reference, "Reference", 100), user.user_id))
            self.audit.log(user.user_id, "case", case_id, "INVOICE",
                           old={"invoiced": str(invoiced)}, new={"invoiced": str(invoiced + value)})
            return cur.lastrowid

    def record_payment(self, user: User, case_id: str, amount, reference: str = "") -> int:
        user.require("payment.record")
        value = to_money(amount, "Payment amount")
        with self.db.transaction():
            case = self._case(case_id)
            invoiced = self._sum_txn(case_id, "INVOICE")
            paid = self._sum_txn(case_id, "PAYMENT")
            if paid + value > invoiced:
                raise ValidationError(
                    f"Payments ({paid + value}) cannot exceed the invoiced amount ({invoiced}).")
            cur = self.db.execute(
                "INSERT INTO financial_transactions (case_id, patient_id, type, amount, txn_date, reference, created_by) "
                "VALUES (?,?,?,?,?,?,?)",
                (case_id, case["patient_id"], "PAYMENT", money_to_float(value),
                 to_iso(self.db.clock.now()), optional_text(reference, "Reference", 100), user.user_id))
            self.audit.log(user.user_id, "case", case_id, "PAYMENT_RECEIVED",
                           old={"paid": str(paid)}, new={"paid": str(paid + value)})
            return cur.lastrowid

    # ---- summaries ------------------------------------------------------------
    def case_summary(self, user: User, case_id: str) -> dict:
        case = self._case(case_id)
        allowed = user.can("finance.view") or (
            user.is_specialist and user.specialist_id == case["specialist_id"])
        if not allowed:
            raise PermissionDeniedError("You may not view the financial summary of this case.")
        estimate = self.case_estimate(case_id)
        actual = self._sum_txn(case_id, "ACTUAL_COST")
        invoiced = self._sum_txn(case_id, "INVOICE")
        paid = self._sum_txn(case_id, "PAYMENT")
        return {"case_id": case_id, "status": case["status"], "audit_status": case["audit_status"],
                "estimate": estimate, "actual": actual, "variance": actual - estimate,
                "variance_note": case["variance_note"], "invoiced": invoiced, "paid": paid,
                "outstanding": invoiced - paid}

    def patient_summary(self, user: User, patient_id: str) -> dict:
        user.require("finance.view")
        if not self.db.one("SELECT 1 FROM patients WHERE patient_id=?", (patient_id,)):
            raise NotFoundError(f"Patient {patient_id} does not exist.")
        budget = self.get_budget(patient_id) or ZERO
        cases = [self.case_summary(user, r["case_id"]) for r in self.db.all(
            "SELECT case_id FROM cases WHERE patient_id=? ORDER BY case_id", (patient_id,))]
        actual = sum((c["actual"] for c in cases), ZERO)
        invoiced = sum((c["invoiced"] for c in cases), ZERO)
        paid = sum((c["paid"] for c in cases), ZERO)
        return {"patient_id": patient_id, "budget": budget,
                "total_estimated": self.patient_estimate(patient_id),
                "total_actual": actual, "remaining_budget": budget - actual,
                "invoiced": invoiced, "paid": paid, "outstanding": invoiced - paid,
                "cases": cases, "warnings": self.budget_warnings(patient_id)}

    # ---- case audit -------------------------------------------------------------
    def audit_case(self, user: User, case_id: str, approve: bool, note: str = "") -> None:
        user.require("audit.case")
        with self.db.transaction():
            case = self._case(case_id)
            if case["status"] != "Completed":
                raise NotEligibleError("Only completed cases can be audited.")
            estimate = self.case_estimate(case_id)
            actual = self._sum_txn(case_id, "ACTUAL_COST")
            new_status = "Approved" if approve else "Rejected"
            self.db.execute("UPDATE cases SET audit_status=? WHERE case_id=?", (new_status, case_id))
            self.audit.log(user.user_id, "case", case_id, "AUDIT",
                           old={"audit_status": case["audit_status"]},
                           new={"audit_status": new_status, "estimate": str(estimate),
                                "actual": str(actual), "difference": str(actual - estimate),
                                "note": optional_text(note, "Note")})
