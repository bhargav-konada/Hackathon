import hashlib
import hmac
import secrets
from fastapi import Header, HTTPException


def require_person_id(x_person_id: str | None = Header(default=None, alias="X-Person-ID")) -> str:
    # Development adapter only. Replace with a verified JWT/OIDC principal in production.
    if not x_person_id or not x_person_id.strip():
        raise HTTPException(401, "Authenticated passenger identity is required.")
    return x_person_id.strip()


def hash_secret(secret: str, salt: str | None = None) -> str:
    salt_hex = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        secret.encode("utf-8"),
        bytes.fromhex(salt_hex),
        100_000,
    ).hex()
    return f"pbkdf2_sha256${salt_hex}${digest}"


def verify_secret(secret: str, stored_hash: str) -> bool:
    try:
        scheme, salt_hex, expected_hex = stored_hash.split("$", 2)
    except ValueError:
        return False
    if scheme != "pbkdf2_sha256":
        return False
    candidate = hash_secret(secret, salt=salt_hex)
    return hmac.compare_digest(candidate, stored_hash)
