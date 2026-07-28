from typing import Optional, List
from sqlalchemy.orm import Session

from app.models.models import RefreshToken


class RefreshTokenRepository:
    def __init__(self, db: Session):
        self.db = db

    def create(self, token: RefreshToken) -> RefreshToken:
        self.db.add(token)
        self.db.commit()
        self.db.refresh(token)
        return token

    def get_by_hash(self, token_hash: str) -> Optional[RefreshToken]:
        return self.db.query(RefreshToken).filter(RefreshToken.token_hash == token_hash).first()

    def save(self, token: RefreshToken) -> RefreshToken:
        self.db.commit()
        self.db.refresh(token)
        return token

    def revoke_family(self, family_id: str):
        """Revokes every token in a rotation chain -- used both for normal logout
        (revoke this session's family) and for reuse-detection (revoke everything
        when a token that was already rotated away gets presented again)."""
        self.db.query(RefreshToken).filter(
            RefreshToken.family_id == family_id,
            RefreshToken.revoked == False,  # noqa: E712
        ).update({"revoked": True})
        self.db.commit()

    def revoke_all_for_user(self, user_id: str):
        """Used after a password reset: any session that existed before the
        password change should not silently survive it."""
        self.db.query(RefreshToken).filter(
            RefreshToken.user_id == user_id,
            RefreshToken.revoked == False,  # noqa: E712
        ).update({"revoked": True})
        self.db.commit()

    def list_active_for_user(self, user_id: str) -> List[RefreshToken]:
        return self.db.query(RefreshToken).filter(
            RefreshToken.user_id == user_id,
            RefreshToken.revoked == False,  # noqa: E712
        ).all()
