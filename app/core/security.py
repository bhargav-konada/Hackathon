from fastapi import Header, HTTPException

def require_person_id(x_person_id: str | None = Header(default=None, alias="X-Person-ID")) -> str:
    # Development adapter only. Replace with a verified JWT/OIDC principal in production.
    if not x_person_id or not x_person_id.strip():
        raise HTTPException(401, "Authenticated passenger identity is required.")
    return x_person_id.strip()
