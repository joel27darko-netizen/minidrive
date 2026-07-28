from typing import Optional
from sqlalchemy.orm import Session

from app.models.models import PasswordResetToken


class ResetTokenRepository:
    def __init__(self, db: Session):
        self.db = db

    def create(self, token: PasswordResetToken) -> PasswordResetToken:
        self.db.add(token)
        self.db.commit()
        self.db.refresh(token)
        return token

    def get_by_token(self, token: str) -> Optional[PasswordResetToken]:
        return self.db.query(PasswordResetToken).filter(PasswordResetToken.token == token).first()

    def invalidate_all_for_user(self, user_id: str):
        self.db.query(PasswordResetToken).filter(
            PasswordResetToken.user_id == user_id,
            PasswordResetToken.used == False,  # noqa: E712
        ).update({"used": True})
        self.db.commit()

    def save(self, token: PasswordResetToken) -> PasswordResetToken:
        self.db.commit()
        self.db.refresh(token)
        return token
