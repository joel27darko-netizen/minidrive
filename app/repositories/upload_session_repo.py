import json
from typing import Optional, List
from sqlalchemy.orm import Session

from app.models.models import UploadSession


class UploadSessionRepository:
    def __init__(self, db: Session):
        self.db = db

    def create(self, session: UploadSession) -> UploadSession:
        self.db.add(session)
        self.db.commit()
        self.db.refresh(session)
        return session

    def get(self, upload_id: str) -> Optional[UploadSession]:
        return self.db.query(UploadSession).filter(UploadSession.id == upload_id).first()

    def get_owned(self, upload_id: str, owner_id: str) -> Optional[UploadSession]:
        return self.db.query(UploadSession).filter(
            UploadSession.id == upload_id, UploadSession.owner_id == owner_id
        ).first()

    def save(self, session: UploadSession) -> UploadSession:
        self.db.commit()
        self.db.refresh(session)
        return session

    def delete(self, session: UploadSession):
        self.db.delete(session)
        self.db.commit()

    @staticmethod
    def get_received_chunks(session: UploadSession) -> List[int]:
        try:
            return json.loads(session.received_chunks)
        except (ValueError, TypeError):
            return []

    @staticmethod
    def set_received_chunks(session: UploadSession, chunks: List[int]):
        session.received_chunks = json.dumps(sorted(set(chunks)))
