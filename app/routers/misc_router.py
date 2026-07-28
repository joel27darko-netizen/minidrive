from typing import List
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user, get_current_admin
from app.models.models import User
from app.schemas.schemas import ActivityOut, UserOut
from app.repositories.share_repo import ActivityRepository
from app.repositories.user_repo import UserRepository

router = APIRouter(prefix="/api", tags=["misc"])


@router.get("/activity", response_model=List[ActivityOut])
def get_activity(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    entries = ActivityRepository(db).list_for_user(user.id)
    return [ActivityOut.model_validate(e) for e in entries]


@router.get("/admin/users", response_model=List[UserOut])
def list_users(admin: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    return UserRepository(db).list_all()
