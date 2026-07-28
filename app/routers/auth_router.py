from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.core.config import settings
from app.core.rate_limit import rate_limit
from app.schemas.schemas import (
    UserCreate, UserLogin, Token, UserOut,
    ForgotPasswordRequest, ForgotPasswordResponse, ResetPasswordRequest,
    RefreshRequest, LogoutRequest,
)
from app.services.auth_service import AuthService
from app.models.models import User

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/register", response_model=Token, dependencies=[Depends(rate_limit(10, 60, "register"))])
def register(data: UserCreate, db: Session = Depends(get_db)):
    service = AuthService(db)
    user = service.register(data)
    access_token, refresh_token = service.issue_token_pair(user)
    return Token(access_token=access_token, refresh_token=refresh_token, user=UserOut.model_validate(user))


@router.post("/login", response_model=Token, dependencies=[Depends(rate_limit(10, 60, "login"))])
def login(data: UserLogin, db: Session = Depends(get_db)):
    service = AuthService(db)
    user = service.authenticate(data)
    access_token, refresh_token = service.issue_token_pair(user)
    return Token(access_token=access_token, refresh_token=refresh_token, user=UserOut.model_validate(user))


@router.post("/refresh", response_model=Token, dependencies=[Depends(rate_limit(30, 60, "refresh"))])
def refresh(data: RefreshRequest, db: Session = Depends(get_db)):
    """
    Exchanges a refresh token for a new (access_token, refresh_token) pair. The
    presented refresh token is rotated -- it's revoked and replaced, so it can't
    be used a second time. See AuthService.refresh_token_pair for the reuse-
    detection behavior if a revoked token is ever presented again.
    """
    service = AuthService(db)
    access_token, refresh_token, user = service.refresh_token_pair(data.refresh_token)
    return Token(access_token=access_token, refresh_token=refresh_token, user=UserOut.model_validate(user))


@router.post("/logout")
def logout(data: LogoutRequest, db: Session = Depends(get_db)):
    """Revokes this session's refresh token family. Doesn't require the access
    token to still be valid -- if it already expired, you should still be able
    to log out cleanly with just the refresh token."""
    service = AuthService(db)
    service.revoke_refresh_token(data.refresh_token)
    return {"status": "logged_out"}


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return user


@router.post(
    "/forgot-password",
    response_model=ForgotPasswordResponse,
    dependencies=[Depends(rate_limit(5, 300, "forgot-password"))],
)
def forgot_password(data: ForgotPasswordRequest, db: Session = Depends(get_db)):
    """
    Always returns a generic success message, whether or not the email is registered,
    so the endpoint can't be used to enumerate valid accounts. In dev mode (no email
    provider configured) the token is also returned directly so you can test the flow.
    Rate-limited more tightly than login/register since it's the classic target for
    both enumeration attempts and mailbombing a victim with reset emails.
    """
    service = AuthService(db)
    token = service.request_password_reset(data.email)
    message = "If that email is registered, a reset link has been sent."
    if settings.EXPOSE_RESET_TOKEN_IN_RESPONSE and token:
        return ForgotPasswordResponse(message=message, reset_token=token)
    return ForgotPasswordResponse(message=message)


@router.post(
    "/reset-password",
    response_model=UserOut,
    dependencies=[Depends(rate_limit(10, 60, "reset-password"))],
)
def reset_password(data: ResetPasswordRequest, db: Session = Depends(get_db)):
    service = AuthService(db)
    user = service.reset_password(data.token, data.new_password)
    return user
