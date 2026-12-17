"""Authentication endpoints for demo SSO login and profile inspection."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status

from api.dependencies import AppContainer, get_container, get_current_principal, get_request_id
from api.schemas import DemoLoginRequest, DemoUsersResponse, LoginResponse, UserProfile
from api.services.security import create_access_token

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.get("/demo-users", response_model=DemoUsersResponse, summary="List synthetic demo users for sign-in")
def list_demo_users(
    request_id: str = Depends(get_request_id),
    container: AppContainer = Depends(get_container),
) -> DemoUsersResponse:
    if not container.settings.allow_demo_login:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Demo user listing is disabled.")
    users = [UserProfile(**u) for u in container.db.list_users()]
    return DemoUsersResponse(request_id=request_id, users=users)


@router.post("/login", response_model=LoginResponse, summary="Issue JWT token for a demo user")
def login_demo_user(
    body: DemoLoginRequest,
    request_id: str = Depends(get_request_id),
    container: AppContainer = Depends(get_container),
) -> LoginResponse:
    if not container.settings.allow_demo_login:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Demo login is disabled.")
    if not body.user_id and not body.email:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Provide user_id or email.")
    user = container.db.get_user(user_id=body.user_id, email=body.email)
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found or inactive.")
    token, ttl = create_access_token(user, container.settings)
    container.db.append_audit(
        user_id=user["user_id"],
        role=user["role"],
        company=user["company"],
        action="USER_LOGIN",
        target=user["user_id"],
        request_id=request_id,
    )
    return LoginResponse(
        request_id=request_id,
        access_token=token,
        expires_in_seconds=ttl,
        user=UserProfile(**user),
    )


@router.get("/me", response_model=UserProfile, summary="Inspect authenticated user claims")
def whoami(principal: dict[str, Any] = Depends(get_current_principal)) -> UserProfile:
    return UserProfile(**{k: principal[k] for k in ("user_id", "name", "email", "company", "department", "role", "active")})
