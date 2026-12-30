# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Agent keys and the record of what each agent did.

Only a signed-in person creates or revokes a key. Nothing reachable with an
agent key calls create_key or revoke_key.
"""
import logging
from typing import Any, Dict, List, Optional

from sqlalchemy import text

from app.core.engine import get_platform_engine, user_scoped_transaction
from app.core.security import generate_token, hash_api_key

log = logging.getLogger(__name__)

KEY_PREFIX = "orbix_agent_"
EXPIRY_CHOICES = (7, 30, 90, 365)


class AgentService:

    @staticmethod
    def create_key(user_id: int, name: str, connection_ids: List[int], expires_days: int) -> str:
        """Create a key and return it. This is the only time it exists in full."""
        name = (name or "").strip()[:100]
        if not name:
            raise ValueError("Give the agent a name.")
        if expires_days not in EXPIRY_CHOICES:
            raise ValueError("Choose one of the listed expiry times.")
        wanted = sorted(set(connection_ids))
        if not wanted:
            raise ValueError("Tick at least one database.")

        raw = KEY_PREFIX + generate_token(24)
        with user_scoped_transaction(user_id) as conn:
            owned = conn.execute(
                text("SELECT COUNT(*) FROM user_database_connections "
                     "WHERE user_id = :uid AND id = ANY(:ids)"),
                {"uid": user_id, "ids": wanted},
            ).scalar()
            if owned != len(wanted):
                raise ValueError("One of those databases does not exist.")
            conn.execute(
                text("""
                    INSERT INTO agent_keys
                        (user_id, name, key_hash, key_prefix, connection_ids, expires_at)
                    VALUES (:uid, :name, :hash, :prefix, :ids,
                            NOW() + make_interval(days => :days))
                """),
                {"uid": user_id, "name": name, "hash": hash_api_key(raw),
                 "prefix": raw[:len(KEY_PREFIX) + 4], "ids": wanted, "days": expires_days},
            )
        return raw

    @staticmethod
    def list_keys(user_id: int) -> List[Dict[str, Any]]:
        with user_scoped_transaction(user_id) as conn:
            rows = conn.execute(
                text("""
                    SELECT k.id, k.name, k.key_prefix, k.expires_at, k.last_used_at,
                           k.revoked_at, k.created_at,
                           CASE WHEN k.revoked_at IS NOT NULL THEN 'revoked'
                                WHEN k.expires_at <= NOW()    THEN 'expired'
                                ELSE 'active' END AS state,
                           ARRAY(SELECT c.connection_name::text
                                 FROM user_database_connections c
                                 WHERE c.id = ANY(k.connection_ids)
                                 ORDER BY c.connection_name) AS databases
                    FROM agent_keys k
                    WHERE k.user_id = :uid
                    ORDER BY k.created_at DESC
                """),
                {"uid": user_id},
            ).mappings().all()
            return [dict(r) for r in rows]

    @staticmethod
    def revoke_key(key_id: int, user_id: int) -> None:
        with user_scoped_transaction(user_id) as conn:
            conn.execute(
                text("UPDATE agent_keys SET revoked_at = NOW() "
                     "WHERE id = :id AND user_id = :uid AND revoked_at IS NULL"),
                {"id": key_id, "uid": user_id},
            )

    @staticmethod
    def validate_key(raw: str) -> Optional[Dict[str, Any]]:
        """
        The live key record, or None. Pre-auth, so it uses the platform engine.

        Looked up by the hash of the whole key, so there is no secret-dependent
        comparison in Python to time. Expiry is decided by the database, which
        owns the clock that set it.
        """
        if not raw.startswith(KEY_PREFIX):
            return None
        with get_platform_engine().begin() as conn:
            row = conn.execute(
                text("""
                    UPDATE agent_keys k SET last_used_at = NOW()
                    FROM users u
                    WHERE k.key_hash = :hash AND k.revoked_at IS NULL
                      AND k.expires_at > NOW()
                      AND u.id = k.user_id AND u.deleted_at IS NULL
                    RETURNING k.id, k.user_id, k.name, k.connection_ids, u.username
                """),
                {"hash": hash_api_key(raw)},
            ).mappings().first()
            return dict(row) if row else None

    @staticmethod
    def record(agent: Dict[str, Any], tool: str, target: Optional[str], ok: bool) -> None:
        with user_scoped_transaction(agent["user_id"]) as conn:
            conn.execute(
                text("INSERT INTO agent_activity (user_id, agent_key_id, tool, target, ok) "
                     "VALUES (:uid, :kid, :tool, :target, :ok)"),
                {"uid": agent["user_id"], "kid": agent["id"], "tool": tool,
                 "target": (target or "")[:300] or None, "ok": ok},
            )

    @staticmethod
    def recent_activity(user_id: int, limit: int = 50) -> List[Dict[str, Any]]:
        with user_scoped_transaction(user_id) as conn:
            rows = conn.execute(
                text("""
                    SELECT a.created_at, k.name AS agent, a.tool, a.target, a.ok
                    FROM agent_activity a JOIN agent_keys k ON k.id = a.agent_key_id
                    WHERE a.user_id = :uid
                    ORDER BY a.created_at DESC, a.id DESC LIMIT :n
                """),
                {"uid": user_id, "n": limit},
            ).mappings().all()
            return [dict(r) for r in rows]
