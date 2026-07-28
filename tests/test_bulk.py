import io


def upload_text(client, headers, filename, content):
    return client.post(
        "/api/files/upload", headers=headers,
        files={"file": (filename, io.BytesIO(content.encode()), "text/plain")},
    ).json()


def test_bulk_routes_do_not_collide_with_node_id_routes(client, auth_headers):
    """
    Regression test for the FastAPI routing-order bug: '/{node_id}/trash' was
    registered before '/bulk/trash', so 'bulk' got greedily matched as a node_id
    and every bulk endpoint 404'd. This exercises the exact request that broke.
    """
    headers, _ = auth_headers
    a = upload_text(client, headers, "a.txt", "a")
    resp = client.post("/api/files/bulk/trash", headers=headers, json={"node_ids": [a["id"]]})
    assert resp.status_code == 200
    assert resp.json()[0]["id"] == a["id"]


def test_bulk_trash_and_restore(client, auth_headers):
    headers, _ = auth_headers
    a = upload_text(client, headers, "a.txt", "a")
    b = upload_text(client, headers, "b.txt", "b")

    trash_resp = client.post("/api/files/bulk/trash", headers=headers, json={"node_ids": [a["id"], b["id"]]})
    assert trash_resp.status_code == 200
    assert len(trash_resp.json()) == 2

    trash_list = client.get("/api/files/trash/list", headers=headers).json()
    assert {a["id"], b["id"]} <= {i["id"] for i in trash_list}

    restore_resp = client.post("/api/files/bulk/restore", headers=headers, json={"node_ids": [a["id"], b["id"]]})
    assert restore_resp.status_code == 200
    assert all(not i["is_trashed"] for i in restore_resp.json())


def test_bulk_move(client, auth_headers):
    headers, _ = auth_headers
    folder = client.post("/api/files/folders", headers=headers, json={"name": "Dest", "parent_id": None}).json()
    a = upload_text(client, headers, "a.txt", "a")
    b = upload_text(client, headers, "b.txt", "b")

    resp = client.post("/api/files/bulk/move", headers=headers, json={
        "node_ids": [a["id"], b["id"]], "new_parent_id": folder["id"],
    })
    assert resp.status_code == 200
    assert all(i["parent_id"] == folder["id"] for i in resp.json())


def test_bulk_delete_permanently(client, auth_headers):
    headers, _ = auth_headers
    a = upload_text(client, headers, "a.txt", "a")
    b = upload_text(client, headers, "b.txt", "b")

    resp = client.request("DELETE", "/api/files/bulk/delete", headers=headers, json={"node_ids": [a["id"], b["id"]]})
    assert resp.status_code == 200
    assert resp.json()["count"] == 2

    listing = client.get("/api/files", headers=headers).json()
    remaining_ids = {i["id"] for i in listing["items"]}
    assert a["id"] not in remaining_ids
    assert b["id"] not in remaining_ids


def test_bulk_actions_skip_invalid_ids_without_erroring(client, auth_headers):
    headers, _ = auth_headers
    a = upload_text(client, headers, "a.txt", "a")
    resp = client.post("/api/files/bulk/trash", headers=headers, json={
        "node_ids": [a["id"], "does-not-exist"],
    })
    assert resp.status_code == 200
    assert len(resp.json()) == 1  # only the valid one succeeded, no 500
