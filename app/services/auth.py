"""Authentication and user administration."""
from __future__ import annotations

from ..database import Database
from ..exceptions import AuthenticationError, NotFoundError, ValidationError
from ..models import SPECIALIST_ROLES, USER_CLASSES, User, user_from_rows
from ..security import check_password_policy, hash_password, verify_password
from ..validators import require_text
from .audit import AuditService

_SPECIALIST_SQL = (
    "SELECT sp.*, s.code, s.name AS specialty_name FROM specialists sp "
    "JOIN specialties s ON s.specialty_id = sp.specialty_id WHERE sp.user_id = ?"
)


class AuthService:
    def __init__(self, db: Database, audit: AuditService):
        self.db = db
        self.audit = audit

    def _load(self, user_row) -> User:
        spec = self.db.one(_SPECIALIST_SQL, (user_row["user_id"],))
        return user_from_rows(user_row, spec)

    def get_user(self, user_id: int) -> User:
        row = self.db.one("SELECT * FROM users WHERE user_id = ?", (user_id,))
        if row is None:
            raise NotFoundError(f"User {user_id} does not exist.")
        return self._load(row)

    def login(self, username: str, password: str) -> User:
        row = self.db.one("SELECT * FROM users WHERE username = ?", ((username or "").strip(),))
        if row is None or not verify_password(password or "", row["password_hash"]):
            raise AuthenticationError("Invalid username or password.")
        if not row["active"]:
            raise AuthenticationError("This account is disabled.")
        user = self._load(row)
        with self.db.transaction():
            self.audit.log(user.user_id, "user", user.user_id, "LOGIN")
        return user

    # ---- administration (system administrator) ---------------------------
    def create_user(self, admin: User, username: str, full_name: str, role: str,
                    password: str, specialty_id: int | None = None,
                    rule_type: str = "PERCENTAGE", rule_value: float = 60.0) -> User:
        admin.require("user.manage")
        username = require_text(username, "Username", 50)
        full_name = require_text(full_name, "Full name", 100)
        if role not in USER_CLASSES:
            raise ValidationError(f"Unknown role '{role}'.")
        check_password_policy(password)
        with self.db.transaction():
            if self.db.one("SELECT 1 FROM users WHERE username = ?", (username,)):
                raise ValidationError(f"Username '{username}' is already taken.")
            cur = self.db.execute(
                "INSERT INTO users (username, full_name, role, password_hash) VALUES (?,?,?,?)",
                (username, full_name, role, hash_password(password)))
            user_id = cur.lastrowid
            if role in SPECIALIST_ROLES:
                if specialty_id is None or not self.db.one(
                        "SELECT 1 FROM specialties WHERE specialty_id = ?", (specialty_id,)):
                    raise ValidationError("A specialist needs a valid specialty.")
                self.db.execute(
                    "INSERT INTO specialists (user_id, specialty_id, rule_type, rule_value) "
                    "VALUES (?,?,?,?)", (user_id, specialty_id, rule_type, rule_value))
            self.audit.log(admin.user_id, "user", user_id, "CREATE",
                           new={"username": username, "role": role})
        return self.get_user(user_id)

    def set_active(self, admin: User, user_id: int, active: bool) -> None:
        admin.require("user.manage")
        if user_id == admin.user_id and not active:
            raise ValidationError("You cannot disable your own account.")
        with self.db.transaction():
            cur = self.db.execute("UPDATE users SET active = ? WHERE user_id = ?",
                                  (1 if active else 0, user_id))
            if cur.rowcount == 0:
                raise NotFoundError(f"User {user_id} does not exist.")
            self.audit.log(admin.user_id, "user", user_id, "SET_ACTIVE", new={"active": active})

    def list_users(self, admin: User) -> list[dict]:
        admin.require("user.manage")
        return [dict(r) for r in self.db.all(
            "SELECT user_id, username, full_name, role, active FROM users ORDER BY user_id")]

    # ---- specialties (administration) ------------------------------------
    def list_specialties(self) -> list[dict]:
        return [dict(r) for r in self.db.all("SELECT * FROM specialties ORDER BY name")]

    def create_specialty(self, user: User, code: str, name: str, template_key: str,
                         description: str = "") -> int:
        user.require("specialty.manage")
        from ..forms import get_form
        get_form(template_key)  # validates the key
        code = require_text(code, "Code", 5).upper()
        name = require_text(name, "Name", 60)
        with self.db.transaction():
            cur = self.db.execute(
                "INSERT INTO specialties (code, name, description, template_key) VALUES (?,?,?,?)",
                (code, name, description, template_key))
            self.audit.log(user.user_id, "specialty", cur.lastrowid, "CREATE",
                           new={"code": code, "name": name})
            return cur.lastrowid

    def list_specialists(self) -> list[dict]:
        return [dict(r) for r in self.db.all(
            "SELECT sp.specialist_id, u.full_name, s.name AS specialty, s.specialty_id, "
            "sp.rule_type, sp.rule_value FROM specialists sp "
            "JOIN users u ON u.user_id = sp.user_id "
            "JOIN specialties s ON s.specialty_id = sp.specialty_id ORDER BY u.full_name")]

    def set_payment_rule(self, admin: User, specialist_id: int, rule_type: str, value: float) -> None:
        admin.require("config.manage")
        if rule_type not in ("PERCENTAGE", "FIXED_FEE"):
            raise ValidationError("Rule type must be PERCENTAGE or FIXED_FEE.")
        if value < 0 or (rule_type == "PERCENTAGE" and value > 100):
            raise ValidationError("Rule value out of range.")
        with self.db.transaction():
            old = self.db.one("SELECT rule_type, rule_value FROM specialists WHERE specialist_id=?",
                              (specialist_id,))
            if old is None:
                raise NotFoundError("Specialist not found.")
            self.db.execute("UPDATE specialists SET rule_type=?, rule_value=? WHERE specialist_id=?",
                            (rule_type, value, specialist_id))
            self.audit.log(admin.user_id, "specialist", specialist_id, "PAYMENT_RULE",
                           old=dict(old), new={"rule_type": rule_type, "rule_value": value})
