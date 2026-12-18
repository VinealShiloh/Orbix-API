"""
OrbixAPI - API Key Service
Business logic for API key generation, validation, and management
"""

from sqlalchemy import text
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any
from app.core.engine import get_platform_engine, user_scoped_transaction
from app.core.security import generate_api_key, hash_api_key, verify_api_key_hash


class APIKeyService:
    """Service for managing API keys"""

    @staticmethod
    def create_key(
        user_id: int,
        name: str,
        expires_days: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Create a new API key.
        The raw key is returned ONCE and never stored.

        Returns:
            Dict with raw_key, id, key_prefix, name
        """
        raw_key = generate_api_key()
        key_hash = hash_api_key(raw_key)
        key_prefix = raw_key[:12]  # "orbix_XXXXXX"

        expires_at = None
        if expires_days:
            expires_at = datetime.utcnow() + timedelta(days=expires_days)

        with user_scoped_transaction(user_id) as conn:
            result = conn.execute(
                text("""
                    INSERT INTO api_keys
                        (user_id, key_hash, key_prefix, name, expires_at, is_active, created_at)
                    VALUES
                        (:user_id, :key_hash, :key_prefix, :name, :expires_at, true, NOW())
                    RETURNING id, key_prefix, name, created_at
                """),
                {
                    "user_id": user_id,
                    "key_hash": key_hash,
                    "key_prefix": key_prefix,
                    "name": name,
                    "expires_at": expires_at,
                },
            ).fetchone()

            return {
                "id": result[0],
                "raw_key": raw_key,
                "key_prefix": result[1],
                "name": result[2],
                "created_at": result[3],
            }

    @staticmethod
    def list_keys(user_id: int) -> List[Dict[str, Any]]:
        """List all API keys for a user (never returns raw keys)."""
        with user_scoped_transaction(user_id) as conn:
            rows = conn.execute(
                text("""
                    SELECT id, key_prefix, name, is_active,
                           expires_at, last_used_at, usage_count,
                           created_at, revoked_at
                    FROM api_keys
                    WHERE user_id = :user_id
                    ORDER BY created_at DESC
                """),
                {"user_id": user_id},
            ).fetchall()

            return [
                {
                    "id": row[0],
                    "key_prefix": row[1],
                    "name": row[2],
                    "is_active": row[3],
                    "expires_at": row[4],
                    "last_used_at": row[5],
                    "usage_count": row[6],
                    "created_at": row[7],
                    "revoked_at": row[8],
                }
                for row in rows
            ]

    @staticmethod
    def revoke_key(key_id: int, user_id: int, reason: str = "User revoked") -> bool:
        """Revoke an API key."""
        with user_scoped_transaction(user_id) as conn:
            result = conn.execute(
                text("""
                    UPDATE api_keys
                    SET is_active = false, revoked_at = NOW(), revoked_reason = :reason
                    WHERE id = :key_id AND user_id = :user_id AND is_active = true
                """),
                {"key_id": key_id, "user_id": user_id, "reason": reason},
            )
            return result.rowcount > 0

    @staticmethod
    def validate_key(raw_key: str) -> Optional[Dict[str, Any]]:
        """
        Validate an API key.
        Returns the key record (with user_id) if valid, None otherwise.
        Also updates last_used_at and increments usage_count.
        """
        # Validation works in two steps:
        #   1. SQL prefix lookup (key_prefix = raw_key[:12]) — narrows to one row.
        #   2. Constant-time hash compare (verify_api_key_hash) — defeats timing oracles.
        # The full key hash is computed inside verify_api_key_hash; no need to
        # compute it again at this scope.
        engine = get_platform_engine()

        with engine.begin() as conn:
            row = conn.execute(
                text("""
                    SELECT id, user_id, name, expires_at, rate_limit_per_minute, key_hash
                    FROM api_keys
                    WHERE key_prefix = :prefix AND is_active = true
                    LIMIT 1
                """),
                {"prefix": raw_key[:12]},
            ).fetchone()

            if not row:
                return None

            # Constant-time comparison — prevents timing oracle on hash value
            if not verify_api_key_hash(raw_key, row[5]):
                return None

            # Check expiration
            if row[3] and row[3] < datetime.utcnow():
                return None

            # Update usage stats
            conn.execute(
                text("""
                    UPDATE api_keys
                    SET last_used_at = NOW(), usage_count = usage_count + 1
                    WHERE id = :key_id
                """),
                {"key_id": row[0]},
            )

            return {
                "id": row[0],
                "user_id": row[1],
                "name": row[2],
                "rate_limit_per_minute": row[4] if row[4] is not None else 100,
            }
