from datetime import datetime
from typing import Optional, List
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


# ---------- Auth / Users ----------

class UserCreate(BaseModel):
    email: EmailStr
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=8, max_length=128)

    @field_validator("username")
    @classmethod
    def username_alnum(cls, v):
        if not v.replace("_", "").isalnum():
            raise ValueError("Username may only contain letters, numbers, and underscores")
        return v


class UserLogin(BaseModel):
    username: str
    password: str


class UserOut(BaseModel):
    id: str
    email: str
    username: str
    role: str
    quota_bytes: int
    used_bytes: int
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class Token(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user: UserOut


class RefreshRequest(BaseModel):
    refresh_token: str


class LogoutRequest(BaseModel):
    refresh_token: str


# ---------- Nodes (files/folders) ----------

class FolderCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    parent_id: Optional[str] = None


class NodeRename(BaseModel):
    name: str = Field(min_length=1, max_length=255)


class NodeMove(BaseModel):
    new_parent_id: Optional[str] = None


class NodeOut(BaseModel):
    id: str
    name: str
    type: str
    parent_id: Optional[str]
    size_bytes: int
    mime_type: Optional[str]
    is_trashed: bool
    created_at: datetime
    updated_at: datetime
    tags: List["TagOut"] = []
    thumbnail_status: str = "none"
    scan_status: str = "none"
    scan_detail: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class BreadcrumbItem(BaseModel):
    id: str
    name: str


class FolderContents(BaseModel):
    current: Optional[NodeOut]
    breadcrumbs: List[BreadcrumbItem]
    items: List[NodeOut]


# ---------- Tags ----------

class TagCreate(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    color: str = Field(default="#6366f1", pattern=r"^#[0-9a-fA-F]{6}$")


class TagOut(BaseModel):
    id: str
    name: str
    color: str

    model_config = ConfigDict(from_attributes=True)


class TagAssign(BaseModel):
    tag_ids: List[str]


# ---------- Bulk actions ----------

class BulkNodeIds(BaseModel):
    node_ids: List[str] = Field(min_length=1)


class BulkMove(BaseModel):
    node_ids: List[str] = Field(min_length=1)
    new_parent_id: Optional[str] = None


# ---------- Duplicate ----------

class DuplicateRequest(BaseModel):
    new_parent_id: Optional[str] = None


# ---------- Password reset ----------

class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str
    new_password: str = Field(min_length=8, max_length=128)


class ForgotPasswordResponse(BaseModel):
    message: str
    reset_token: Optional[str] = None


# ---------- Chunked / resumable uploads ----------

class UploadInitRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    total_size: int = Field(gt=0)
    parent_id: Optional[str] = None
    content_type: Optional[str] = None


class UploadInitResponse(BaseModel):
    upload_id: str
    chunk_size: int
    total_chunks: int
    received_chunks: List[int] = []


class UploadStatusResponse(BaseModel):
    upload_id: str
    total_chunks: int
    received_chunks: List[int]
    status: str


class ChunkAck(BaseModel):
    upload_id: str
    received_chunks: List[int]
    total_chunks: int
    progress_percent: float


# ---------- Sharing ----------

class ShareCreate(BaseModel):
    expires_in_hours: Optional[int] = Field(default=None, ge=1, le=24 * 365)
    can_edit: bool = False


class ShareOut(BaseModel):
    id: str
    token: str
    node_id: str
    can_edit: bool
    expires_at: Optional[datetime]
    created_at: datetime
    revoked: bool
    url: str

    model_config = ConfigDict(from_attributes=True)


# ---------- Activity ----------

class ActivityOut(BaseModel):
    id: str
    action: str
    target_name: Optional[str]
    detail: Optional[str]
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


# ---------- Misc ----------

class StorageUsage(BaseModel):
    used_bytes: int
    quota_bytes: int
    percent_used: float
