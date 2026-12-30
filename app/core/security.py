# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI - Security Utilities
Password hashing, encryption, and token generation
"""

from functools import lru_cache
import secrets
import hashlib
import hmac
from datetime import datetime, timedelta, timezone
from typing import Optional
from passlib.context import CryptContext
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
import base64
from app.core.config import settings


# Password hashing context - using PBKDF2-SHA256
pwd_context = CryptContext(schemes=["pbkdf2_sha256"], deprecated="auto")

# Marker prefix for ciphertext produced by the v2 key-derivation path.
# Legacy rows (no prefix) are still decryptable via the SHA256 fallback.
_V2_PREFIX = "v2:"
_PBKDF2_ITERATIONS = 200_000


def hash_password(password: str) -> str:
    """
    Hash a password using pbkdf2_sha256
    
    Args:
        password: Plain text password
    
    Returns:
        Hashed password string
    """
    return pwd_context.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """
    Verify a password against its hash
    
    Args:
        plain_password: Plain text password
        hashed_password: Hashed password from database
    
    Returns:
        True if password matches, False otherwise.
        Returns False (does not raise) when the stored hash is malformed —
        a corrupt DB row must not 500 the login endpoint.
    """
    try:
        return pwd_context.verify(plain_password, hashed_password)
    except (ValueError, TypeError):
        return False
    except Exception:
        # passlib raises UnknownHashError (subclass of ValueError in recent
        # versions, but standalone in older) for unrecognized hash formats.
        return False


def _derive_key_v2() -> bytes:
    """PBKDF2HMAC-SHA256, salted, 200k iterations — current key derivation."""
    return _pbkdf2(settings.db_encryption_key, settings.db_encryption_salt or "orbix_default_salt_v1")


@lru_cache(maxsize=4)
def _pbkdf2(secret: str, salt: str) -> bytes:
    # Slow on purpose, and every API call decrypts a connection password. The
    # result is as secret as `secret`, which settings already holds in memory.
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt.encode(),
        iterations=_PBKDF2_ITERATIONS,
    )
    return base64.urlsafe_b64encode(kdf.derive(secret.encode()))


def _derive_key_legacy() -> bytes:
    """SHA256 (no salt) — legacy derivation, retained only for decrypting old rows."""
    key = hashlib.sha256(settings.db_encryption_key.encode()).digest()
    return base64.urlsafe_b64encode(key)


def get_encryption_key() -> bytes:
    """Current encryption key (v2)."""
    return _derive_key_v2()


def encrypt_string(plain_text: str) -> str:
    """Encrypt a string (used for database credentials). Always emits v2 format."""
    if not plain_text:
        return ""

    fernet = Fernet(_derive_key_v2())
    encrypted = fernet.encrypt(plain_text.encode()).decode()
    return f"{_V2_PREFIX}{encrypted}"


def decrypt_string(encrypted_text: str) -> str:
    """
    Decrypt a string.
    v2 rows are prefixed 'v2:' and use PBKDF2 key; legacy rows use SHA256 key.
    """
    if not encrypted_text:
        return ""

    if encrypted_text.startswith(_V2_PREFIX):
        token = encrypted_text[len(_V2_PREFIX):].encode()
        return Fernet(_derive_key_v2()).decrypt(token).decode()

    # Legacy (pre-v2) rows — SHA256 key, no prefix.
    try:
        return Fernet(_derive_key_legacy()).decrypt(encrypted_text.encode()).decode()
    except InvalidToken:
        # Last-ditch: maybe token was v2 but prefix got stripped somewhere.
        return Fernet(_derive_key_v2()).decrypt(encrypted_text.encode()).decode()


def generate_token(length: int = 32) -> str:
    """
    Generate a secure random token
    
    Args:
        length: Length of token in bytes (default 32)
    
    Returns:
        URL-safe random token string
    """
    return secrets.token_urlsafe(length)


def generate_reset_token() -> tuple[str, datetime]:
    """Generate password reset token with 24-hour expiry."""
    token = generate_token(32)
    expiry = datetime.now(timezone.utc) + timedelta(hours=24)
    return token, expiry


def generate_otp_code() -> str:
    """Generate a 6-digit numeric OTP for use alongside a reset token."""
    import random
    return f"{random.SystemRandom().randint(0, 999999):06d}"


def generate_verification_token() -> tuple[str, datetime]:
    """Generate email verification token with 24-hour expiry."""
    token = generate_token(32)
    expiry = datetime.now(timezone.utc) + timedelta(hours=24)
    return token, expiry


def validate_password_strength(password: str) -> tuple[bool, Optional[str]]:
    """
    Validate password meets security requirements
    
    Args:
        password: Password to validate
    
    Returns:
        Tuple of (is_valid, error_message)
    """
    if len(password) < 8:
        return False, "Password must be at least 8 characters long"
    
    if not any(c.isupper() for c in password):
        return False, "Password must contain at least one uppercase letter"
    
    if not any(c.islower() for c in password):
        return False, "Password must contain at least one lowercase letter"
    
    if not any(c.isdigit() for c in password):
        return False, "Password must contain at least one number"
    
    return True, None


def generate_api_key() -> str:
    """
    Generate API key for generated APIs

    Returns:
        API key string (e.g. orbix_q7xK9mP2nL8vW3...)
    """
    return f"orbix_{generate_token(24)}"


def hash_api_key(api_key: str) -> str:
    """
    Hash an API key for storage using SHA-256.
    API keys are high-entropy so SHA-256 is sufficient (no need for passlib).
    """
    return hashlib.sha256(api_key.encode()).hexdigest()


def verify_api_key_hash(plain_key: str, stored_hash: str) -> bool:
    """Constant-time comparison to prevent timing attacks on key validation."""
    return hmac.compare_digest(hash_api_key(plain_key), stored_hash)


# --- JWT Functions ---

def create_jwt_token(user_id: int, expires_minutes: int = 60) -> str:
    """
    Create a JWT token for API authentication.

    Args:
        user_id: The platform user ID
        expires_minutes: Token lifetime in minutes (default 60)

    Returns:
        Encoded JWT string
    """
    import jwt

    payload = {
        "user_id": user_id,
        "exp": datetime.now(timezone.utc) + timedelta(minutes=expires_minutes),
        "iat": datetime.now(timezone.utc),
        "iss": "orbixapi",
    }
    return jwt.encode(payload, settings.session_secret_key, algorithm="HS256")


def verify_jwt_token(token: str) -> Optional[dict]:
    """
    Verify and decode a JWT token.

    Returns:
        Decoded payload dict or None if invalid/expired.
    """
    import jwt

    try:
        payload = jwt.decode(
            token,
            settings.session_secret_key,
            algorithms=["HS256"],
        )
        return payload
    except (jwt.ExpiredSignatureError, jwt.InvalidTokenError):
        return None


# Session token generation (for cookie-based auth)
def generate_session_token() -> str:
    """
    Generate session token for user authentication

    Returns:
        Session token string
    """
    return generate_token(32)