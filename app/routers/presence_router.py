import logging
from typing import Dict, Optional

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Query
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.core.security import decode_access_token
from app.repositories.user_repo import UserRepository

logger = logging.getLogger("minidrive")

router = APIRouter()


class PresenceManager:
    """
    Tracks which users are currently viewing which folder, in memory. This resets on
    server restart and doesn't scale beyond a single process -- for that you'd back it
    with Redis pub/sub -- but it's enough to demonstrate real-time presence for a
    single-instance deployment.
    """

    def __init__(self):
        # folder_id ("" for root) -> {user_id: {"username": str, "sockets": set[WebSocket]}}
        self.rooms: Dict[str, Dict[str, dict]] = {}

    async def join(self, folder_id: str, user_id: str, username: str, ws: WebSocket):
        room = self.rooms.setdefault(folder_id, {})
        if user_id not in room:
            room[user_id] = {"username": username, "sockets": set()}
        room[user_id]["sockets"].add(ws)
        await self.broadcast_presence(folder_id)

    async def leave(self, folder_id: str, user_id: str, ws: WebSocket):
        room = self.rooms.get(folder_id)
        if not room or user_id not in room:
            return
        room[user_id]["sockets"].discard(ws)
        if not room[user_id]["sockets"]:
            del room[user_id]
        if not room:
            self.rooms.pop(folder_id, None)
        else:
            await self.broadcast_presence(folder_id)

    def viewers(self, folder_id: str) -> list:
        room = self.rooms.get(folder_id, {})
        return [{"user_id": uid, "username": info["username"]} for uid, info in room.items()]

    async def broadcast_presence(self, folder_id: str):
        room = self.rooms.get(folder_id, {})
        payload = {"type": "presence", "folder_id": folder_id, "viewers": self.viewers(folder_id)}
        dead = []
        for info in room.values():
            for sock in info["sockets"]:
                try:
                    await sock.send_json(payload)
                except Exception:
                    dead.append((info, sock))
        for info, sock in dead:
            info["sockets"].discard(sock)

    async def broadcast_folder_changed(self, folder_id: Optional[str], event: str, actor_user_id: Optional[str] = None):
        """
        Notifies everyone else currently viewing `folder_id` that something in it
        changed (upload, rename, move, trash, tag update, etc). Deliberately a
        lightweight "something changed, go refetch" signal rather than a diff --
        the client just reloads the folder listing, which is far simpler and more
        robust than trying to keep every client's in-memory state patched to match
        every possible mutation shape.

        The acting user's own sockets are excluded: their UI already reflects the
        change from their own API response, so re-notifying them would just cause
        a redundant, flicker-inducing refetch.
        """
        room_key = _room_key(folder_id)
        room = self.rooms.get(room_key, {})
        if not room:
            return
        payload = {"type": "folder_changed", "folder_id": folder_id, "event": event}
        dead = []
        for uid, info in room.items():
            if uid == actor_user_id:
                continue
            for sock in info["sockets"]:
                try:
                    await sock.send_json(payload)
                except Exception:
                    dead.append((info, sock))
        for info, sock in dead:
            info["sockets"].discard(sock)


presence = PresenceManager()


def _room_key(folder_id: Optional[str]) -> str:
    return folder_id or ""


@router.websocket("/ws/presence")
async def presence_ws(websocket: WebSocket, token: str = Query(...), folder_id: str = Query(default="")):
    payload = decode_access_token(token)
    if not payload or "sub" not in payload:
        await websocket.close(code=4401)
        return

    db: Session = SessionLocal()
    try:
        user = UserRepository(db).get_by_id(payload["sub"])
    finally:
        db.close()

    if not user or not user.is_active:
        await websocket.close(code=4401)
        return

    room_key = _room_key(folder_id)
    await websocket.accept()
    await presence.join(room_key, user.id, user.username, websocket)

    try:
        while True:
            # Clients may send {"folder_id": "..."} to switch rooms without reconnecting.
            msg = await websocket.receive_json()
            new_folder = _room_key(msg.get("folder_id"))
            if new_folder != room_key:
                await presence.leave(room_key, user.id, websocket)
                room_key = new_folder
                await presence.join(room_key, user.id, user.username, websocket)
    except WebSocketDisconnect:
        pass
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"presence websocket error: {exc}")
    finally:
        await presence.leave(room_key, user.id, websocket)
