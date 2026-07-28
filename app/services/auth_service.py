import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import hash_password, verify_password, create_access_token, hash_token
from app.models.models import User, UserRole, PasswordResetToken, RefreshToken
from app.repositories.user_repo import UserRepository
from app.repositories.reset_token_repo import ResetTokenRepository
from app.repositories.refresh_token_repo import RefreshTokenRepository
from app.schemas.schemas import UserCreate, UserLogin

logger = logging.getLogger("minidrive")

RESET_TOKEN_TTL_MINUTES = 30


class AuthService:
    def __init__(self, db: Session):
        self.db = db
        self.repo = UserRepository(db)
        self.reset_tokens = ResetTokenRepository(db)
        self.refresh_tokens = RefreshTokenRepository(db)

    def register(self, data: UserCreate) -> User:
        if self.repo.get_by_username(data.username):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Username already taken")
        if self.repo.get_by_email(data.email):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Email already registered")

        # first ever user becomes admin, for convenience in a fresh deployment
        is_first_user = len(self.repo.list_all()) == 0

        user = User(
            email=data.email,
            username=data.username,
            hashed_password=hash_password(data.password),
            role=UserRole.ADMIN if is_first_user else UserRole.USER,
            quota_bytes=settings.DEFAULT_QUOTA_BYTES,
        )
        return self.repo.create(user)

    def authenticate(self, data: UserLogin) -> User:
        user = self.repo.get_by_username(data.username)
        if not user or not verify_password(data.password, user.hashed_password):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid username or password")
        if not user.is_active:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Account is disabled")
        return user

    def issue_token(self, user: User) -> str:
        return create_access_token({"sub": user.id, "role": user.role.value})

    # ---------------- Refresh tokens ----------------

    def issue_token_pair(self, user: User) -> Tuple[str, str]:
        """Issues a fresh (access_token, refresh_token) pair, starting a new
        rotation family -- i.e. a new login session, independent of any others
        the user has open on other devices."""
        access_token = self.issue_token(user)
        refresh_token = self._create_refresh_token(user, family_id=secrets.token_hex(16))
        return access_token, refresh_token

    def _create_refresh_token(self, user: User, family_id: str) -> str:
        raw_token = secrets.token_urlsafe(32)
        record = RefreshToken(
            user_id=user.id,
            token_hash=hash_token(raw_token),
            family_id=family_id,
            expires_at=datetime.now(timezone.utc) + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
        )
        self.refresh_tokens.create(record)
        return raw_token

    def refresh_token_pair(self, raw_refresh_token: str) -> Tuple[str, str, User]:
        """
        Validates and rotates a refresh token: the presented token is revoked and
        a new one is issued in its place (same family). Returns a new access token,
        a new refresh token, and the user.

        Reuse detection: if the presented token was already revoked (meaning it
        was already rotated away, or is simply invalid/stolen-and-used), the
        entire rotation family is revoked as a precaution -- this forces
        re-login on every device using that session chain, which is the correct
        conservative response to a suspected token theft.
        """
        record = self.refresh_tokens.get_by_hash(hash_token(raw_refresh_token))
        if not record:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid refresh token")

        if record.revoked:
            self.refresh_tokens.revoke_family(record.family_id)
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                "This refresh token was already used. All sessions from it have been revoked as a precaution -- please log in again.",
            )

        expires_at = record.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at < datetime.now(timezone.utc):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Refresh token has expired, please log in again")

        user = self.repo.get_by_id(record.user_id)
        if not user or not user.is_active:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Account no longer available")

        record.revoked = True
        self.refresh_tokens.save(record)

        new_refresh_token = self._create_refresh_token(user, family_id=record.family_id)
        new_access_token = self.issue_token(user)
        return new_access_token, new_refresh_token, user

    def revoke_refresh_token(self, raw_refresh_token: str):
        """Used on logout: revokes just this session's rotation family, leaving
        any other devices/sessions the user is logged in on untouched."""
        record = self.refresh_tokens.get_by_hash(hash_token(raw_refresh_token))
        if record:
            self.refresh_tokens.revoke_family(record.family_id)

    # ---------------- Password reset ----------------

    def request_password_reset(self, email: str) -> Optional[str]:
        """
        Generates a reset token if the email matches a user. Always returns None to the
        caller for unmatched emails (so the API never reveals whether an email is registered).

        There's no email provider wired up here, so the token is logged server-side to
        simulate "sending" it. In a real deployment, swap the logger.info call for an
        actual email send, and set settings.EXPOSE_RESET_TOKEN_IN_RESPONSE = False so the
        token is never returned directly by the API.
        """
        user = self.repo.get_by_email(email)
        if not user:
            return None

        self.reset_tokens.invalidate_all_for_user(user.id)
        raw_token = secrets.token_urlsafe(32)
        record = PasswordResetToken(
            user_id=user.id,
            token=raw_token,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=RESET_TOKEN_TTL_MINUTES),
        )
        self.reset_tokens.create(record)
        logger.info(f"[password reset] token for {email}: {raw_token} (expires in {RESET_TOKEN_TTL_MINUTES}m)")
        return raw_token

    def reset_password(self, token: str, new_password: str) -> User:
        record = self.reset_tokens.get_by_token(token)
        if not record or record.used:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid or already-used reset token")
        expires_at = record.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at < datetime.now(timezone.utc):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Reset token has expired")

        user = self.repo.get_by_id(record.user_id)
        if not user:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")

        user.hashed_password = hash_password(new_password)
        self.repo.save(user)

        record.used = True
        self.reset_tokens.save(record)

        # a stolen session shouldn't silently survive its owner changing the password
        self.refresh_tokens.revoke_all_for_user(user.id)
        return user
