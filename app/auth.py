import hmac
from typing import Optional
from fastapi import Header, HTTPException, Query, Security, status
from fastapi.security import APIKeyHeader
from app.config import settings

header_admin_token = APIKeyHeader(name="X-Admin-Token", auto_error=False)
header_export_token = APIKeyHeader(name="X-Export-Token", auto_error=False)
header_authorization = APIKeyHeader(name="Authorization", auto_error=False)


def safe_compare(val1: str, val2: str) -> bool:
    """Perform constant-time string comparison to prevent timing attacks."""
    if not val1 or not val2:
        return False
    return hmac.compare_digest(val1.encode("utf-8"), val2.encode("utf-8"))


def extract_bearer_token(authorization_header: Optional[str]) -> Optional[str]:
    """Extract token string from 'Bearer <token>' Authorization header."""
    if not authorization_header:
        return None
    parts = authorization_header.strip().split()
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1]
    return authorization_header.strip()


def verify_admin(
    x_admin_token: Optional[str] = Security(header_admin_token),
    authorization: Optional[str] = Security(header_authorization),
    token: Optional[str] = Query(None),
) -> bool:
    """FastAPI dependency to verify admin authentication.

    Accepts token via X-Admin-Token header, Authorization Bearer header, or query param.
    """
    configured_token = settings.ADMIN_TOKEN
    if not configured_token:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="ADMIN_TOKEN is not configured on server",
        )

    provided_tokens = [
        x_admin_token,
        extract_bearer_token(authorization),
        token,
    ]

    for candidate in provided_tokens:
        if candidate and safe_compare(candidate, configured_token):
            return True

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or missing admin authentication token",
    )


def verify_export(
    x_export_token: Optional[str] = Security(header_export_token),
    authorization: Optional[str] = Security(header_authorization),
    token: Optional[str] = Query(None),
) -> bool:
    """FastAPI dependency to verify export authentication.

    Accepts token via X-Export-Token header, Authorization Bearer header, or query param.
    If EXPORT_TOKEN is not explicitly configured, falls back to ADMIN_TOKEN if set.
    """
    configured_token = settings.EXPORT_TOKEN or settings.ADMIN_TOKEN
    if not configured_token:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="EXPORT_TOKEN is not configured on server",
        )

    provided_tokens = [
        x_export_token,
        extract_bearer_token(authorization),
        token,
    ]

    for candidate in provided_tokens:
        if candidate and safe_compare(candidate, configured_token):
            return True

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or missing export authentication token",
    )
