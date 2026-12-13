"""Reusable input validation helpers."""
from __future__ import annotations

import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from .exceptions import ValidationError

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE = re.compile(r"^\+?[\d\s\-().]{6,20}$")


def require_text(value, field: str, max_len: int = 200) -> str:
    text = (value or "").strip() if isinstance(value, str) or value is None else str(value).strip()
    if not text:
        raise ValidationError(f"{field} is required.")
    if len(text) > max_len:
        raise ValidationError(f"{field} must be at most {max_len} characters.")
    return text


def optional_text(value, field: str, max_len: int = 500) -> str:
    text = (value or "").strip() if isinstance(value, str) or value is None else str(value).strip()
    if len(text) > max_len:
        raise ValidationError(f"{field} must be at most {max_len} characters.")
    return text


def validate_email(value: str, required: bool = False) -> str:
    text = (value or "").strip()
    if not text:
        if required:
            raise ValidationError("Email is required.")
        return ""
    if not _EMAIL.match(text):
        raise ValidationError(f"'{text}' is not a valid email address.")
    return text


def validate_phone(value: str, required: bool = False) -> str:
    text = (value or "").strip()
    if not text:
        if required:
            raise ValidationError("Phone is required.")
        return ""
    if not _PHONE.match(text):
        raise ValidationError(f"'{text}' is not a valid phone number.")
    return text


def parse_date(value, field: str = "Date") -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = (value or "").strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValidationError(f"{field} must be a valid date (YYYY-MM-DD or DD/MM/YYYY).")


def to_money(value, field: str = "Amount", allow_zero: bool = False) -> Decimal:
    """Convert to a 2-decimal Decimal; reject negatives, zero (unless allowed), NaN."""
    try:
        amount = Decimal(str(value).replace(",", ".").replace("€", "").strip())
    except (InvalidOperation, ValueError):
        raise ValidationError(f"{field} must be a number.") from None
    if not amount.is_finite():
        raise ValidationError(f"{field} must be a finite number.")
    amount = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if amount < 0 or (amount == 0 and not allow_zero):
        raise ValidationError(f"{field} must be greater than zero.")
    return amount


def money_to_float(amount: Decimal) -> float:
    return float(amount)


def as_money(value) -> Decimal:
    """Database REAL -> Decimal rounded to cents."""
    return Decimal(str(value or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
