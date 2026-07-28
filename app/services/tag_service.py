from typing import List

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.models import Tag, User
from app.repositories.tag_repo import TagRepository
from app.repositories.node_repo import NodeRepository


class TagService:
    def __init__(self, db: Session):
        self.db = db
        self.tags = TagRepository(db)
        self.nodes = NodeRepository(db)

    def list_tags(self, owner: User) -> List[Tag]:
        return self.tags.list_for_owner(owner.id)

    def create_tag(self, owner: User, name: str, color: str) -> Tag:
        if self.tags.find_by_name(owner.id, name):
            raise HTTPException(status.HTTP_409_CONFLICT, "A tag with that name already exists")
        tag = Tag(owner_id=owner.id, name=name, color=color)
        return self.tags.create(tag)

    def delete_tag(self, owner: User, tag_id: str):
        tag = self.tags.get_owned(tag_id, owner.id)
        if not tag:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Tag not found")
        self.tags.delete(tag)

    def set_node_tags(self, owner: User, node_id: str, tag_ids: List[str]):
        node = self.nodes.get_owned(node_id, owner.id)
        if not node:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
        tags = []
        for tid in tag_ids:
            tag = self.tags.get_owned(tid, owner.id)
            if not tag:
                raise HTTPException(status.HTTP_404_NOT_FOUND, f"Tag {tid} not found")
            tags.append(tag)
        node.tags = tags
        self.nodes.save(node)
        return node

    def nodes_with_tag(self, owner: User, tag_id: str):
        tag = self.tags.get_owned(tag_id, owner.id)
        if not tag:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Tag not found")
        return self.tags.nodes_with_tag(owner.id, tag_id)
