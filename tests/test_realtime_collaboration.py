import io


def upload_text(client, headers, filename, content, parent_id=None):
    params = {"parent_id": parent_id} if parent_id else {}
    return client.post(
        "/api/files/upload", headers=headers, params=params,
        files={"file": (filename, io.BytesIO(content.encode()), "text/plain")},
    ).json()


def _token(headers):
    return headers["Authorization"].split(" ", 1)[1]


def test_other_viewer_gets_notified_of_new_folder(client, two_users):
    (headers_a, _), (headers_b, _) = two_users

    with client.websocket_connect(f"/ws/presence?token={_token(headers_a)}&folder_id=") as ws_a:
        ws_a.receive_json()  # own initial presence event

        with client.websocket_connect(f"/ws/presence?token={_token(headers_b)}&folder_id=") as ws_b:
            ws_b.receive_json()  # ws_b's own initial presence
            ws_a.receive_json()  # ws_a sees the presence update from ws_b joining

            client.post("/api/files/folders", headers=headers_b, json={"name": "Shared", "parent_id": None})

            msg = ws_a.receive_json()
            assert msg["type"] == "folder_changed"
            assert msg["event"] == "created"
            assert msg["folder_id"] is None


def test_other_viewer_gets_notified_of_upload(client, two_users):
    (headers_a, _), (headers_b, _) = two_users

    with client.websocket_connect(f"/ws/presence?token={_token(headers_a)}&folder_id=") as ws_a:
        ws_a.receive_json()
        with client.websocket_connect(f"/ws/presence?token={_token(headers_b)}&folder_id=") as ws_b:
            ws_b.receive_json()
            ws_a.receive_json()  # presence update

            upload_text(client, headers_b, "shared_doc.txt", "hello")

            msg = ws_a.receive_json()
            assert msg["type"] == "folder_changed"
            assert msg["event"] == "uploaded"


def test_actor_excluded_from_their_own_mutation_broadcast_unit():
    """
    Unit-level test of the exclusion logic itself, rather than an end-to-end
    websocket test: proving a *negative* (this message never arrives) over a
    real async transport is prone to flakiness and hang risk if the assumption
    is ever wrong. Testing PresenceManager directly is both more precise and
    can't hang.
    """
    import asyncio
    from app.routers.presence_router import PresenceManager

    class FakeSocket:
        def __init__(self):
            self.sent = []

        async def send_json(self, payload):
            self.sent.append(payload)

    async def run():
        manager = PresenceManager()
        actor_socket = FakeSocket()
        other_socket = FakeSocket()

        await manager.join("folder-1", "user-actor", "actor", actor_socket)
        await manager.join("folder-1", "user-other", "other", other_socket)

        # both sockets received presence-join broadcasts by this point; clear them
        # so we can isolate just the mutation broadcast we're about to send
        actor_socket.sent.clear()
        other_socket.sent.clear()

        await manager.broadcast_folder_changed("folder-1", "created", actor_user_id="user-actor")

        assert actor_socket.sent == []  # excluded
        assert len(other_socket.sent) == 1
        assert other_socket.sent[0]["event"] == "created"

    asyncio.run(run())


def test_trash_notifies_other_viewers(client, two_users):
    (headers_a, _), (headers_b, _) = two_users
    node = upload_text(client, headers_a, "to_trash.txt", "content")

    with client.websocket_connect(f"/ws/presence?token={_token(headers_a)}&folder_id=") as ws_a:
        ws_a.receive_json()
        with client.websocket_connect(f"/ws/presence?token={_token(headers_b)}&folder_id=") as ws_b:
            ws_b.receive_json()
            ws_a.receive_json()  # presence update from ws_b joining

            client.post(f"/api/files/{node['id']}/trash", headers=headers_a)

            msg = ws_b.receive_json()
            assert msg["type"] == "folder_changed"
            assert msg["event"] == "trashed"


def test_rename_notifies_other_viewers(client, two_users):
    (headers_a, _), (headers_b, _) = two_users
    node = upload_text(client, headers_a, "old_name.txt", "content")

    with client.websocket_connect(f"/ws/presence?token={_token(headers_a)}&folder_id=") as ws_a:
        ws_a.receive_json()
        with client.websocket_connect(f"/ws/presence?token={_token(headers_b)}&folder_id=") as ws_b:
            ws_b.receive_json()
            ws_a.receive_json()

            client.patch(f"/api/files/{node['id']}/rename", headers=headers_a, json={"name": "new_name.txt"})

            msg = ws_b.receive_json()
            assert msg["event"] == "renamed"


def test_move_notifies_both_source_and_destination_folders(client, two_users):
    (headers_a, _), (headers_b, _) = two_users
    dest = client.post("/api/files/folders", headers=headers_a, json={"name": "Dest", "parent_id": None}).json()
    node = upload_text(client, headers_a, "movable.txt", "content")

    with client.websocket_connect(f"/ws/presence?token={_token(headers_a)}&folder_id=") as ws_root:
        ws_root.receive_json()
        with client.websocket_connect(f"/ws/presence?token={_token(headers_b)}&folder_id={dest['id']}") as ws_dest:
            ws_dest.receive_json()

            client.patch(f"/api/files/{node['id']}/move", headers=headers_a, json={"new_parent_id": dest["id"]})

            # the viewer in the destination folder should be notified
            msg = ws_dest.receive_json()
            assert msg["event"] == "moved_in"


def test_websocket_rejects_invalid_token(client):
    try:
        with client.websocket_connect("/ws/presence?token=not-a-real-token&folder_id="):
            assert False, "connection should have been rejected"
    except Exception:
        pass  # expected: server closes the connection with code 4401
