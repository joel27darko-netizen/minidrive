from datetime import datetime, timedelta, timezone
from typing import Optional, List, Tuple

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.models import ShareLink, Node, User, NodeType, ScanStatus
from app.repositories.share_repo import ShareRepository
from app.repositories.node_repo import NodeRepository


class ShareService:
    def __init__(self, db: Session):
        self.db = db
        self.shares = ShareRepository(db)
        self.nodes = NodeRepository(db)

    def create_share(self, owner: User, node_id: str, can_edit: bool, expires_in_hours: Optional[int]) -> ShareLink:
        node = self.nodes.get_owned(node_id, owner.id)
        if not node or node.is_trashed:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
        self._reject_if_infected(node)

        expires_at = None
        if expires_in_hours:
            expires_at = datetime.now(timezone.utc) + timedelta(hours=expires_in_hours)

        share = ShareLink(node_id=node.id, created_by=owner.id, can_edit=can_edit, expires_at=expires_at)
        return self.shares.create(share)

    def resolve_token(self, token: str) -> Node:
        share = self.shares.get_by_token(token)
        if not share or share.revoked:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Share link not found or revoked")
        if share.expires_at and share.expires_at.replace(tzinfo=timezone.utc) < datetime.now(timezone.utc):
            raise HTTPException(status.HTTP_410_GONE, "This share link has expired")
        node = self.nodes.get(share.node_id)
        if not node or node.is_trashed:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Shared item no longer exists")
        return node

    def revoke(self, owner: User, share_id: str):
        share = self.shares.get(share_id)
        if not share or share.created_by != owner.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Share not found")
        share.revoked = True
        self.shares.save(share)

    def list_for_node(self, owner: User, node_id: str):
        node = self.nodes.get_owned(node_id, owner.id)
        if not node:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
        return self.shares.list_for_node(node.id)

    # ---------------- Folder share browsing ----------------

    def browse_shared_folder(self, token: str, folder_id: Optional[str] = None) -> Tuple[Node, List[Node], List[Node]]:
        """
        Returns (current_folder, breadcrumbs, items) for browsing inside a shared
        folder. `breadcrumbs` stops at the share root -- a public link should never
        reveal the folder structure *above* what was actually shared.
        """
        root = self.resolve_token(token)
        if root.type != NodeType.FOLDER:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "This share is a file, not a folder")

        target_id = folder_id or root.id
        if not self.nodes.is_descendant_or_self(target_id, root.id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found within this shared folder")

        target = self.nodes.get(target_id)
        if not target or target.is_trashed or target.type != NodeType.FOLDER:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Folder not found")

        breadcrumbs = self._breadcrumbs_within_share(root.id, target)
        items = self.nodes.list_children(target.owner_id, target.id, sort_by="name", order="asc")
        return target, breadcrumbs, items

    def _breadcrumbs_within_share(self, root_id: str, target: Node) -> List[Node]:
        chain = []
        node = target
        while node is not None:
            chain.append(node)
            if node.id == root_id:
                break
            node = self.nodes.get(node.parent_id) if node.parent_id else None
        return list(reversed(chain))

    def resolve_shared_file(self, token: str, node_id: Optional[str] = None) -> Node:
        """
        Resolves a specific file within a share for download/preview. If `node_id`
        is omitted, defaults to the share's own node (the simple single-file-share
        case). Otherwise, `node_id` must be a descendant of the shared root -- this
        is what stops a folder share token from being used to reach files outside
        what was actually shared.
        """
        root = self.resolve_token(token)
        target_id = node_id or root.id

        if not self.nodes.is_descendant_or_self(target_id, root.id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found within this share")

        node = self.nodes.get(target_id)
        if not node or node.is_trashed or node.type != NodeType.FILE:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "File not found")

        self._reject_if_infected(node)
        return node

    @staticmethod
    def _reject_if_infected(node: Node):
        if node.scan_status == ScanStatus.INFECTED:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "This file was flagged as unsafe by malware scanning and is unavailable.",
            )
