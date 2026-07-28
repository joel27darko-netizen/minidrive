import io


def upload_text(client, headers, filename, content, parent_id=None):
    params = {"parent_id": parent_id} if parent_id else {}
    return client.post(
        "/api/files/upload", headers=headers, params=params,
        files={"file": (filename, io.BytesIO(content.encode()), "text/plain")},
    ).json()


def test_duplicate_file_creates_copy_with_suffix(client, auth_headers):
    headers, _ = auth_headers
    node = upload_text(client, headers, "report.txt", "content")

    resp = client.post(f"/api/files/{node['id']}/duplicate", headers=headers, json={})
    assert resp.status_code == 200
    assert resp.json()["name"] == "report (copy).txt"


def test_duplicate_twice_increments_suffix(client, auth_headers):
    headers, _ = auth_headers
    node = upload_text(client, headers, "doc.txt", "content")
    client.post(f"/api/files/{node['id']}/duplicate", headers=headers, json={})
    second = client.post(f"/api/files/{node['id']}/duplicate", headers=headers, json={})
    assert second.json()["name"] == "doc (copy 2).txt"


def test_duplicate_reuses_disk_blob(client, auth_headers):
    headers, _ = auth_headers
    import os as _os
    from app.core.config import settings
    unique_content = f"some shared content {_os.urandom(8).hex()}"

    def blob_count():
        return len([p for p in settings.STORAGE_ROOT.rglob("*") if p.is_file() and p.name != ".gitkeep"])

    node = upload_text(client, headers, "orig.txt", unique_content)
    before = blob_count()
    client.post(f"/api/files/{node['id']}/duplicate", headers=headers, json={})
    after = blob_count()
    assert after == before  # duplicate shares the same physical blob, no new file on disk

    usage = client.get("/api/files/usage", headers=headers).json()
    assert usage["used_bytes"] >= len(unique_content) * 2  # but logical usage still counts both


def test_duplicate_folder_is_recursive(client, auth_headers):
    headers, _ = auth_headers
    folder = client.post("/api/files/folders", headers=headers, json={"name": "Project", "parent_id": None}).json()
    upload_text(client, headers, "inner.txt", "inner content", parent_id=folder["id"])

    resp = client.post(f"/api/files/{folder['id']}/duplicate", headers=headers, json={})
    assert resp.status_code == 200
    new_folder = resp.json()
    assert new_folder["name"] == "Project (copy)"

    contents = client.get(f"/api/files?parent_id={new_folder['id']}", headers=headers).json()
    assert [i["name"] for i in contents["items"]] == ["inner.txt"]


def test_duplicate_to_different_folder_no_rename_needed(client, auth_headers):
    headers, _ = auth_headers
    dest = client.post("/api/files/folders", headers=headers, json={"name": "Dest", "parent_id": None}).json()
    node = upload_text(client, headers, "movable.txt", "content")

    resp = client.post(f"/api/files/{node['id']}/duplicate", headers=headers, json={"new_parent_id": dest["id"]})
    assert resp.status_code == 200
    assert resp.json()["name"] == "movable.txt"  # no name collision in the destination
    assert resp.json()["parent_id"] == dest["id"]
