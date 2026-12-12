"""Custom exception hierarchy.

Every error the application raises on purpose derives from MedicalCenterError,
so the GUI can catch one base class and show a friendly message.
"""
from __future__ import annotations

from datetime import datetime


class MedicalCenterError(Exception):
    """Base class for all application errors."""


class AuthenticationError(MedicalCenterError):
    """Wrong credentials, inactive account, or no valid session."""


class PermissionDeniedError(MedicalCenterError):
    """The user's role does not allow this action."""


class ValidationError(MedicalCenterError):
    """Input failed validation or violated a database constraint."""


class NotFoundError(MedicalCenterError):
    """A requested record does not exist."""


class ConflictError(MedicalCenterError):
    """Scheduling conflict, duplicate record or stale version."""


class RecordLockedError(MedicalCenterError):
    """Another user currently holds the edit lock on the patient record."""

    def __init__(self, holder_name: str, expiry: datetime):
        self.holder_name = holder_name
        self.expiry = expiry
        super().__init__(
            f"This patient's record is currently being edited by {holder_name}. "
            f"Please wait (the lock expires at {expiry:%H:%M}), request access, "
            f"or open the record read-only."
        )


class LockLostError(MedicalCenterError):
    """The user does not (or no longer does) hold the edit lock."""


class NotEligibleError(MedicalCenterError):
    """A case does not meet the rules for the requested financial action."""


class DuplicatePaymentError(MedicalCenterError):
    """A specialist payment was already calculated for this case."""


class NotificationError(MedicalCenterError):
    """A reminder could not be delivered."""


class FileOperationError(MedicalCenterError):
    """Import / export / attachment file problem."""
