"""Specialist payment calculation with configurable rules."""
from __future__ import annotations

from abc import ABC, abstractmethod
from decimal import ROUND_HALF_UP, Decimal

from ..clock import to_iso
from ..database import Database
from ..exceptions import (DuplicatePaymentError, NotEligibleError, NotFoundError,
                          ValidationError)
from ..models import User
from ..validators import as_money, money_to_float, optional_text
from .audit import AuditService
from .finance import FinancialService


class PaymentRule(ABC):
    """Strategy interface: how a specialist is paid for one case."""
    rule_type: str = ""

    @abstractmethod
    def calculate(self, basis_amount: Decimal, procedure_count: int) -> Decimal: ...

    @property
    @abstractmethod
    def rate(self) -> float:
        """The number stored with the payment (percentage or fee)."""

    @abstractmethod
    def describe(self) -> str: ...


class PercentageRule(PaymentRule):
    rule_type = "PERCENTAGE"

    def __init__(self, percent: float):
        if not 0 <= percent <= 100:
            raise ValidationError("Percentage must be between 0 and 100.")
        self.percent = Decimal(str(percent))

    def calculate(self, basis_amount, procedure_count):
        return (basis_amount * self.percent / Decimal(100)).quantize(Decimal("0.01"), ROUND_HALF_UP)

    @property
    def rate(self):
        return float(self.percent)

    def describe(self):
        return f"{format(self.percent.normalize(), 'f')}% of eligible actual cost"


class FixedFeeRule(PaymentRule):
    rule_type = "FIXED_FEE"

    def __init__(self, fee: float):
        if fee < 0:
            raise ValidationError("Fee cannot be negative.")
        self.fee = Decimal(str(fee))

    def calculate(self, basis_amount, procedure_count):
        return (self.fee * procedure_count).quantize(Decimal("0.01"), ROUND_HALF_UP)

    @property
    def rate(self):
        return float(self.fee)

    def describe(self):
        return f"fixed fee {format(self.fee.normalize(), 'f')} per procedure"


def rule_from_settings(rule_type: str, value: float) -> PaymentRule:
    if rule_type == "PERCENTAGE":
        return PercentageRule(value)
    if rule_type == "FIXED_FEE":
        return FixedFeeRule(value)
    raise ValidationError(f"Unknown payment rule '{rule_type}'.")


class PaymentService:
    def __init__(self, db: Database, audit: AuditService, finance: FinancialService):
        self.db = db
        self.audit = audit
        self.finance = finance

    def calculate(self, user: User, case_id: str) -> dict:
        """Calculate (and store) the specialist payment for ONE eligible case."""
        user.require("payment.calculate")
        with self.db.transaction():
            case = self.db.one("SELECT * FROM cases WHERE case_id=?", (case_id,))
            if case is None:
                raise NotFoundError(f"Case {case_id} does not exist.")
            if case["status"] != "Completed":
                raise NotEligibleError("The case is not completed.")
            if case["audit_status"] != "Approved":
                raise NotEligibleError("The case costs have not been audited and approved.")
            if self.db.one("SELECT 1 FROM specialist_payments WHERE case_id=?", (case_id,)):
                raise DuplicatePaymentError("A payment was already calculated for this case.")
            spec = self.db.one("SELECT * FROM specialists WHERE specialist_id=?", (case["specialist_id"],))
            rule = rule_from_settings(spec["rule_type"], spec["rule_value"])
            basis = self.finance._sum_txn(case_id, "ACTUAL_COST")
            count = self.db.one(
                "SELECT COALESCE(SUM(procedure_count),0) AS n FROM treatment_plans "
                "WHERE case_id=? AND approval_status != 'Rejected'", (case_id,))["n"] or 1
            amount = rule.calculate(basis, count)
            now = to_iso(self.db.clock.now())
            cur = self.db.execute(
                "INSERT INTO specialist_payments (specialist_id, case_id, basis_amount, rule_type, rate, "
                "amount, calculated_on, approver_id) VALUES (?,?,?,?,?,?,?,?)",
                (case["specialist_id"], case_id, money_to_float(basis), rule.rule_type, rule.rate,
                 money_to_float(amount), now, user.user_id))
            self.audit.log(user.user_id, "payment", cur.lastrowid, "CALCULATED",
                           new={"case": case_id, "basis": str(basis), "rule": rule.describe(),
                                "amount": str(amount)})
            return {"payment_id": cur.lastrowid, "case_id": case_id, "basis": basis,
                    "rule": rule.describe(), "amount": amount}

    def mark_paid(self, user: User, payment_id: int, reference: str) -> None:
        user.require("payment.record")
        ref = optional_text(reference, "Payment reference", 100)
        if not ref:
            raise ValidationError("A payment reference is required.")
        with self.db.transaction():
            row = self.db.one("SELECT * FROM specialist_payments WHERE payment_id=?", (payment_id,))
            if row is None:
                raise NotFoundError(f"Payment {payment_id} does not exist.")
            if row["status"] == "Paid":
                raise ValidationError("This payment is already marked as paid.")
            self.db.execute("UPDATE specialist_payments SET status='Paid', reference=? WHERE payment_id=?",
                            (ref, payment_id))
            self.audit.log(user.user_id, "payment", payment_id, "PAID",
                           old={"status": row["status"]}, new={"status": "Paid", "reference": ref})

    def list_payments(self, user: User, start: str | None = None, end: str | None = None) -> list[dict]:
        user.require("payment.calculate")
        sql = ("SELECT p.*, u.full_name AS specialist FROM specialist_payments p "
               "JOIN specialists sp ON sp.specialist_id=p.specialist_id "
               "JOIN users u ON u.user_id=sp.user_id WHERE 1=1")
        params: list = []
        if start:
            sql += " AND p.calculated_on >= ?"
            params.append(start)
        if end:
            sql += " AND p.calculated_on <= ?"
            params.append(end + " 23:59:59")
        sql += " ORDER BY p.payment_id"
        return [dict(r) for r in self.db.all(sql, tuple(params))]

    def eligible_cases(self, user: User) -> list[dict]:
        """Completed + approved cases that have no payment yet."""
        user.require("payment.calculate")
        return [dict(r) for r in self.db.all(
            "SELECT case_id, patient_id, specialist_id FROM cases c WHERE status='Completed' "
            "AND audit_status='Approved' AND NOT EXISTS "
            "(SELECT 1 FROM specialist_payments p WHERE p.case_id=c.case_id) ORDER BY case_id")]
