import hashlib
import hmac
from collections.abc import Callable
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request, status

from app.core.config import Settings
from app.core.database import get_app_settings

VALID_ROLES: frozenset[str] = frozenset({"viewer", "bookkeeper", "cpa", "admin"})
WORKER_TRIGGER_ROLES: frozenset[str] = frozenset({"cpa", "admin"})


@dataclass(frozen=True, slots=True)
class ActorContext:
    """Resolved authenticated caller context for RBAC-protected operations."""

    actor: str
    role: str
    auth_scheme: str


def sign_rbac_token(actor: str, role: str, secret: str) -> str:
    """Create a deterministic HMAC-SHA256 bearer token for RBAC verification."""
    cleaned_actor = actor.strip()
    cleaned_role = role.strip().lower()
    payload = f"{cleaned_actor}:{cleaned_role}"
    signature = hmac.new(
        secret.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{payload}:{signature}"


def verify_rbac_token(token: str, secret: str) -> ActorContext | None:
    """Verify an HMAC-SHA256 bearer token and return ActorContext if valid."""
    parts = token.strip().split(":")
    if len(parts) != 3:
        return None
    actor, role, supplied_sig = parts[0].strip(), parts[1].strip().lower(), parts[2].strip()
    if not actor or role not in VALID_ROLES or not supplied_sig:
        return None
    expected_sig = hmac.new(
        secret.encode("utf-8"),
        f"{actor}:{role}".encode(),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(supplied_sig, expected_sig):
        return None
    return ActorContext(actor=actor, role=role, auth_scheme="bearer")


def resolve_actor_context(request: Request, settings: Settings) -> ActorContext:
    """Extract caller identity and role from Bearer token or X-User-Role header."""
    auth_header = (request.headers.get("authorization") or "").strip()
    if auth_header:
        scheme, _, raw_token = auth_header.partition(" ")
        if scheme.lower() != "bearer" or not raw_token.strip():
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid Authorization header format. Expected 'Bearer <token>'.",
            )
        ctx = verify_rbac_token(raw_token, settings.auth_secret_key)
        if ctx is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or tampered RBAC bearer token.",
            )
        return ctx

    role_header = (request.headers.get("x-user-role") or "").strip().lower()
    if role_header:
        if settings.app_env.strip().lower() == "production":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Signed Bearer token is required in production.",
            )
        if role_header not in VALID_ROLES:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    f"Unknown role '{role_header}'. "
                    f"Valid roles: {', '.join(sorted(VALID_ROLES))}."
                ),
            )
        actor = (request.headers.get("x-actor") or f"{role_header}-user").strip()[:120]
        return ActorContext(
            actor=actor or f"{role_header}-user",
            role=role_header,
            auth_scheme="header",
        )

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=(
            "Authentication required: provide an Authorization Bearer token "
            "or X-User-Role header."
        ),
    )


def require_roles(allowed_roles: frozenset[str]) -> Callable[..., ActorContext]:
    """Build a FastAPI dependency enforcing that the caller holds an allowed role."""

    def _dependency(
        request: Request,
        settings: Settings = Depends(get_app_settings),
    ) -> ActorContext:
        ctx = resolve_actor_context(request, settings)
        if ctx.role not in allowed_roles:
            allowed_list = ", ".join(sorted(allowed_roles))
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    f"Role '{ctx.role}' is not authorized for this action. "
                    f"Allowed roles: {allowed_list}."
                ),
            )
        return ctx

    return _dependency
