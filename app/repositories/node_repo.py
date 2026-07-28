from typing import Optional, List
from sqlalchemy.orm import Session
from sqlalchemy import or_, asc, desc

from app.models.models import Node, NodeType, FileVersion

SORTABLE_FIELDS = {
    "name": Node.name,
    "size": Node.size_bytes,
    "created": Node.created_at,
    "updated": Node.updated_at,
    "type": Node.type,
}


class NodeRepository:
    def __init__(self, db: Session):
        self.db = db

    def get(self, node_id: str) -> Optional[Node]:
        return self.db.query(Node).filter(Node.id == node_id).first()

    def get_owned(self, node_id: str, owner_id: str) -> Optional[Node]:
        return self.db.query(Node).filter(
            Node.id == node_id, Node.owner_id == owner_id
        ).first()

    def get_owned_many(self, node_ids: List[str], owner_id: str) -> List[Node]:
        return self.db.query(Node).filter(
            Node.id.in_(node_ids), Node.owner_id == owner_id
        ).all()

    def find_by_name_in_folder(self, owner_id: str, parent_id: Optional[str], name: str) -> Optional[Node]:
        return self.db.query(Node).filter(
            Node.owner_id == owner_id,
            Node.parent_id == parent_id,
            Node.name == name,
            Node.is_trashed == False,  # noqa: E712
        ).first()

    def list_children(
        self,
        owner_id: str,
        parent_id: Optional[str],
        sort_by: str = "name",
        order: str = "asc",
    ) -> List[Node]:
        col = SORTABLE_FIELDS.get(sort_by, Node.name)
        direction = desc if order == "desc" else asc
        q = self.db.query(Node).filter(
            Node.owner_id == owner_id,
            Node.parent_id == parent_id,
            Node.is_trashed == False,  # noqa: E712
        )
        # folders first, always, then the requested sort within each group
        return q.order_by(Node.type.desc(), direction(col)).all()

    def list_trash(self, owner_id: str) -> List[Node]:
        return self.db.query(Node).filter(
            Node.owner_id == owner_id,
            Node.is_trashed == True,  # noqa: E712
        ).order_by(Node.trashed_at.desc()).all()

    def search(self, owner_id: str, query: str, include_content: bool = True) -> List[Node]:
        like = f"%{query}%"
        filters = [Node.name.ilike(like)]
        if include_content:
            filters.append(Node.content_text.ilike(like))
        return self.db.query(Node).filter(
            Node.owner_id == owner_id,
            Node.is_trashed == False,  # noqa: E712
            or_(*filters),
        ).order_by(Node.type.desc(), Node.name.asc()).all()

    def find_by_hash(self, owner_id: str, content_hash: str) -> Optional[Node]:
        """Find an existing non-trashed file with the same content hash, for dedup."""
        return self.db.query(Node).filter(
            Node.owner_id == owner_id,
            Node.type == NodeType.FILE,
            Node.content_hash == content_hash,
            Node.is_trashed == False,  # noqa: E712
        ).first()

    def find_all_by_hash(self, content_hash: str) -> List[Node]:
        """All nodes (any owner, including trashed) sharing this content hash --
        used to propagate a malware scan verdict to every node referencing the
        same physical bytes, since identical content is identically (in)fected
        regardless of who uploaded which logical copy."""
        return self.db.query(Node).filter(Node.content_hash == content_hash).all()

    def find_resolved_scan_verdict_by_hash(self, content_hash: str):
        """A node with this content hash that already has a final scan verdict
        (clean/infected/error), if one exists -- lets a new upload of identical
        content reuse that verdict instantly instead of re-scanning bytes that
        were already scanned."""
        from app.models.models import ScanStatus
        return self.db.query(Node).filter(
            Node.content_hash == content_hash,
            Node.scan_status.in_([ScanStatus.CLEAN, ScanStatus.INFECTED, ScanStatus.ERROR]),
        ).first()

    def create(self, node: Node) -> Node:
        self.db.add(node)
        self.db.commit()
        self.db.refresh(node)
        return node

    def save(self, node: Node) -> Node:
        self.db.commit()
        self.db.refresh(node)
        return node

    def delete_permanently(self, node: Node):
        self.db.delete(node)
        self.db.commit()

    def get_descendants(self, node_id: str) -> List[Node]:
        """Recursively collect all descendant nodes (for folder delete/move)."""
        result = []
        children = self.db.query(Node).filter(Node.parent_id == node_id).all()
        for child in children:
            result.append(child)
            if child.type == NodeType.FOLDER:
                result.extend(self.get_descendants(child.id))
        return result

    def is_descendant_or_self(self, node_id: str, ancestor_id: str) -> bool:
        """
        True if `node_id` is `ancestor_id` itself, or lives anywhere underneath it
        in the folder tree. Used to validate that a public folder-share link can
        only be used to reach files/folders actually inside the shared subtree --
        without this check, a folder share token could be used to browse or
        download completely unrelated content by just passing a different id.
        """
        current_id = node_id
        seen = set()
        while current_id is not None:
            if current_id == ancestor_id:
                return True
            if current_id in seen:
                return False  # cycle guard, should never happen but never loop forever
            seen.add(current_id)
            node = self.get(current_id)
            if not node:
                return False
            current_id = node.parent_id
        return False

    def count_hash_references(self, content_hash: str, exclude_node_id: Optional[str] = None) -> int:
        """Count how many nodes (across all users) still reference a given content hash."""
        q = self.db.query(Node).filter(Node.content_hash == content_hash)
        if exclude_node_id:
            q = q.filter(Node.id != exclude_node_id)
        return q.count()

    def add_version(self, version: FileVersion) -> FileVersion:
        self.db.add(version)
        self.db.commit()
        self.db.refresh(version)
        return version
