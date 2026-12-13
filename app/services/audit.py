"""Audit trail for important clinical and financial changes."""
from __future__ import annotations

import json

from ..clock import to_iso
from ..database import Database
from ..models import User


def _dump(value) -> str | None:
    if value is None:
        return None
    return json.dumps(value, default=str, ensure_ascii=False, sort_keys=True)


class AuditService:
    def __init__(self, db: Database):
        self.db = db

    def log(self, user_id: int | None, entity: str, entity_id, action: str,
            old=None, new=None) -> None:
        self.db.execute(
            "INSERT INTO audit_log (user_id, entity, entity_id, action, old_value, new_value, ts) "
            "VALUES (?,?,?,?,?,?,?)",
            (user_id, entity, str(entity_id), action, _dump(old), _dump(new),
             to_iso(self.db.clock.now())),
        )

    def entries(self, user: User, entity: str | None = None, entity_id: str | None = None,
                limit: int = 500) -> list[dict]:
        user.require("audit.view")
        sql = ("SELECT a.*, COALESCE(u.full_name,'system') AS user_name FROM audit_log a "
               "LEFT JOIN users u ON u.user_id = a.user_id WHERE 1=1")
        params: list = []
        if entity:
            sql += " AND a.entity = ?"
            params.append(entity)
        if entity_id:
            sql += " AND a.entity_id = ?"
            params.append(str(entity_id))
        sql += " ORDER BY a.audit_id DESC LIMIT ?"
        params.append(limit)
        return [dict(r) for r in self.db.all(sql, tuple(params))]
