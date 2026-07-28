from typing import Optional, List
from sqlalchemy.orm import Session

from app.models.models import ShareLink, ActivityLog


class ShareRepository:
    def __init__(self, db: Session):
        self.db = db

    def create(self, share: ShareLink) -> ShareLink:
        self.db.add(share)
        self.db.commit()
        self.db.refresh(share)
        return share

    def get_by_token(self, token: str) -> Optional[ShareLink]:
        return self.db.query(ShareLink).filter(ShareLink.token == token).first()

    def get(self, share_id: str) -> Optional[ShareLink]:
        return self.db.query(ShareLink).filter(ShareLink.id == share_id).first()

    def list_for_node(self, node_id: str) -> List[ShareLink]:
        return self.db.query(ShareLink).filter(ShareLink.node_id == node_id).all()

    def save(self, share: ShareLink) -> ShareLink:
        self.db.commit()
        self.db.refresh(share)
        return share


class ActivityRepository:
    def __init__(self, db: Session):
        self.db = db

    def log(self, entry: ActivityLog) -> ActivityLog:
        self.db.add(entry)
        self.db.commit()
        self.db.refresh(entry)
        return entry

    def list_for_user(self, user_id: str, limit: int = 50) -> List[ActivityLog]:
        return self.db.query(ActivityLog).filter(
            ActivityLog.user_id == user_id
        ).order_by(ActivityLog.created_at.desc()).limit(limit).all()
