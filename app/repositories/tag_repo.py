from typing import Optional, List
from sqlalchemy.orm import Session

from app.models.models import Tag, Node


class TagRepository:
    def __init__(self, db: Session):
        self.db = db

    def list_for_owner(self, owner_id: str) -> List[Tag]:
        return self.db.query(Tag).filter(Tag.owner_id == owner_id).order_by(Tag.name.asc()).all()

    def get_owned(self, tag_id: str, owner_id: str) -> Optional[Tag]:
        return self.db.query(Tag).filter(Tag.id == tag_id, Tag.owner_id == owner_id).first()

    def find_by_name(self, owner_id: str, name: str) -> Optional[Tag]:
        return self.db.query(Tag).filter(Tag.owner_id == owner_id, Tag.name == name).first()

    def create(self, tag: Tag) -> Tag:
        self.db.add(tag)
        self.db.commit()
        self.db.refresh(tag)
        return tag

    def delete(self, tag: Tag):
        self.db.delete(tag)
        self.db.commit()

    def nodes_with_tag(self, owner_id: str, tag_id: str) -> List[Node]:
        return (
            self.db.query(Node)
            .join(Node.tags)
            .filter(Node.owner_id == owner_id, Node.is_trashed == False, Tag.id == tag_id)  # noqa: E712
            .all()
        )
