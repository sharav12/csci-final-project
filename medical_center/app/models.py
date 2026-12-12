"""Domain model: user hierarchy with role-based permissions.

User (abstract)
 ├── Receptionist
 ├── FinanceUser
 ├── SystemAdmin
 └── Specialist (abstract: knows its specialty)
      ├── Dentist
      ├── Podiatrist
      └── OtherSpecialist
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from .exceptions import PermissionDeniedError


class User(ABC):
    role: str = ""
    role_label: str = ""

    def __init__(self, user_id: int, username: str, full_name: str, active: bool = True):
        self.user_id = user_id
        self.username = username
        self.full_name = full_name
        self.active = active

    @property
    @abstractmethod
    def permissions(self) -> frozenset[str]:
        """Permission strings granted to this role."""

    def can(self, permission: str) -> bool:
        return permission in self.permissions

    def require(self, permission: str) -> None:
        if not self.can(permission):
            raise PermissionDeniedError(
                f"Your role ({self.role_label}) is not allowed to perform this action "
                f"[{permission}]."
            )

    @property
    def is_specialist(self) -> bool:
        return False

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self.username}>"


class Receptionist(User):
    role = "RECEPTIONIST"
    role_label = "Receptionist / Administrator"

    @property
    def permissions(self) -> frozenset[str]:
        return frozenset({
            "patient.create", "patient.view", "patient.edit",
            "appointment.manage", "appointment.view", "reminder.manage",
            "case.view", "budget.manage", "estimate.approve",
            "report.generate", "specialty.manage", "finance.view",
        })


class FinanceUser(User):
    role = "FINANCE"
    role_label = "Finance / Accountant"

    @property
    def permissions(self) -> frozenset[str]:
        return frozenset({
            "patient.view", "case.view", "audit.case", "payment.calculate",
            "payment.record", "report.generate", "audit.view", "finance.view",
        })


class SystemAdmin(User):
    role = "SYSADMIN"
    role_label = "System Administrator"

    @property
    def permissions(self) -> frozenset[str]:
        return frozenset({"user.manage", "config.manage", "audit.view", "specialty.manage"})


class Specialist(User, ABC):
    """Abstract base of all clinical users."""

    def __init__(self, user_id, username, full_name, active=True, *,
                 specialist_id: int, specialty_id: int, specialty_code: str,
                 specialty_name: str = ""):
        super().__init__(user_id, username, full_name, active)
        self.specialist_id = specialist_id
        self.specialty_id = specialty_id
        self.specialty_code = specialty_code
        self.specialty_name = specialty_name

    @property
    def is_specialist(self) -> bool:
        return True

    @property
    def permissions(self) -> frozenset[str]:
        return frozenset({
            "patient.view", "patient.edit", "case.view", "case.create", "case.edit",
            "clinical.view", "cost.record", "appointment.view",
        })


class Dentist(Specialist):
    role = "DENTIST"
    role_label = "Dentist"


class Podiatrist(Specialist):
    role = "PODIATRIST"
    role_label = "Podiatrist"


class OtherSpecialist(Specialist):
    role = "OTHER_SPECIALIST"
    role_label = "Other Specialist"


USER_CLASSES: dict[str, type[User]] = {
    cls.role: cls
    for cls in (Receptionist, FinanceUser, SystemAdmin, Dentist, Podiatrist, OtherSpecialist)
}
SPECIALIST_ROLES = ("DENTIST", "PODIATRIST", "OTHER_SPECIALIST")


def user_from_rows(user_row, specialist_row=None) -> User:
    """Build the right User subclass from database rows."""
    cls = USER_CLASSES[user_row["role"]]
    base = (user_row["user_id"], user_row["username"], user_row["full_name"], bool(user_row["active"]))
    if issubclass(cls, Specialist):
        if specialist_row is None:
            raise ValueError("Specialist user is missing its specialist profile.")
        return cls(*base,
                   specialist_id=specialist_row["specialist_id"],
                   specialty_id=specialist_row["specialty_id"],
                   specialty_code=specialist_row["code"],
                   specialty_name=specialist_row["specialty_name"])
    return cls(*base)


@dataclass(frozen=True)
class LockInfo:
    patient_id: str
    holder_id: int
    holder_name: str
    start: object
    expiry: object
