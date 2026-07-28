from typing import List

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.models import User
from app.schemas.schemas import TagCreate, TagOut, NodeOut
from app.services.tag_service import TagService

router = APIRouter(prefix="/api/tags", tags=["tags"])


@router.get("", response_model=List[TagOut])
def list_tags(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return TagService(db).list_tags(user)


@router.post("", response_model=TagOut)
def create_tag(data: TagCreate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return TagService(db).create_tag(user, data.name, data.color)


@router.delete("/{tag_id}")
def delete_tag(tag_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    TagService(db).delete_tag(user, tag_id)
    return {"status": "deleted"}


@router.get("/{tag_id}/nodes", response_model=List[NodeOut])
def nodes_with_tag(tag_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    nodes = TagService(db).nodes_with_tag(user, tag_id)
    return [NodeOut.model_validate(n) for n in nodes]
