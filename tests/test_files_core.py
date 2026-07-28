import io


def upload_text(client, headers, filename, content, parent_id=None):
    params = {"parent_id": parent_id} if parent_id else {}
    resp = client.post(
        "/api/files/upload",
        headers=headers,
        params=params,
        files={"file": (filename, io.BytesIO(content.encode()), "text/plain")},
    )
    return resp


def test_create_folder(client, auth_headers):
    headers, _ = auth_headers
    resp = client.post("/api/files/folders", headers=headers, json={"name": "Docs", "parent_id": None})
    assert resp.status_code == 200
    assert resp.json()["type"] == "folder"


def test_folder_name_collision_rejected(client, auth_headers):
    headers, _ = auth_headers
    client.post("/api/files/folders", headers=headers, json={"name": "Dup", "parent_id": None})
    resp = client.post("/api/files/folders", headers=headers, json={"name": "Dup", "parent_id": None})
    assert resp.status_code == 409


def test_upload_and_list_root(client, auth_headers):
    headers, _ = auth_headers
    resp = upload_text(client, headers, "hello.txt", "hello world")
    assert resp.status_code == 200
    node = resp.json()
    assert node["name"] == "hello.txt"
    assert node["size_bytes"] == len("hello world")

    listing = client.get("/api/files", headers=headers)
    assert listing.status_code == 200
    names = [i["name"] for i in listing.json()["items"]]
    assert "hello.txt" in names


def test_list_root_with_empty_parent_id_behaves_like_omitted(client, auth_headers):
    """Regression test: `?parent_id=` (empty string) must be treated as root, not a lookup failure."""
    headers, _ = auth_headers
    resp = client.get("/api/files?parent_id=", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["items"] == []


def test_blocked_extension_rejected(client, auth_headers):
    headers, _ = auth_headers
    resp = client.post(
        "/api/files/upload", headers=headers,
        files={"file": ("virus.exe", io.BytesIO(b"malicious"), "application/octet-stream")},
    )
    assert resp.status_code == 400


def test_reupload_same_name_creates_version(client, auth_headers):
    headers, _ = auth_headers
    r1 = upload_text(client, headers, "doc.txt", "version one")
    node_id = r1.json()["id"]

    r2 = upload_text(client, headers, "doc.txt", "version two, much longer content")
    assert r2.status_code == 200
    assert r2.json()["id"] == node_id  # same node, updated in place
    assert r2.json()["size_bytes"] == len("version two, much longer content")


def test_dedup_shares_disk_blob(client, auth_headers, tmp_path):
    headers, _ = auth_headers
    from app.core.config import settings
    import os as _os
    unique_content = f"identical content here {_os.urandom(8).hex()}"

    def blob_count():
        return len([p for p in settings.STORAGE_ROOT.rglob("*") if p.is_file() and p.name != ".gitkeep"])

    before = blob_count()
    upload_text(client, headers, "a.txt", unique_content)
    after_first = blob_count()
    assert after_first == before + 1  # new content -> new blob

    upload_text(client, headers, "b.txt", unique_content)
    after_second = blob_count()
    assert after_second == after_first  # identical content -> no new blob

    usage = client.get("/api/files/usage", headers=headers).json()
    # logical usage still counts both files even though disk usage didn't grow
    assert usage["used_bytes"] == len(unique_content) * 2


def test_rename(client, auth_headers):
    headers, _ = auth_headers
    node = upload_text(client, headers, "old.txt", "content").json()
    resp = client.patch(f"/api/files/{node['id']}/rename", headers=headers, json={"name": "new.txt"})
    assert resp.status_code == 200
    assert resp.json()["name"] == "new.txt"


def test_move(client, auth_headers):
    headers, _ = auth_headers
    folder = client.post("/api/files/folders", headers=headers, json={"name": "Target", "parent_id": None}).json()
    node = upload_text(client, headers, "movable.txt", "content").json()

    resp = client.patch(f"/api/files/{node['id']}/move", headers=headers, json={"new_parent_id": folder["id"]})
    assert resp.status_code == 200
    assert resp.json()["parent_id"] == folder["id"]


def test_download_returns_correct_bytes(client, auth_headers):
    headers, _ = auth_headers
    node = upload_text(client, headers, "readme.txt", "the exact content").json()
    resp = client.get(f"/api/files/{node['id']}/download", headers=headers)
    assert resp.status_code == 200
    assert resp.content == b"the exact content"


def test_trash_and_restore(client, auth_headers):
    headers, _ = auth_headers
    node = upload_text(client, headers, "temp.txt", "content").json()

    trashed = client.post(f"/api/files/{node['id']}/trash", headers=headers)
    assert trashed.status_code == 200
    assert trashed.json()["is_trashed"] is True

    listing = client.get("/api/files", headers=headers).json()
    assert node["id"] not in [i["id"] for i in listing["items"]]

    trash_list = client.get("/api/files/trash/list", headers=headers).json()
    assert node["id"] in [i["id"] for i in trash_list]

    restored = client.post(f"/api/files/{node['id']}/restore", headers=headers)
    assert restored.status_code == 200
    assert restored.json()["is_trashed"] is False


def test_delete_permanently_frees_quota(client, auth_headers):
    headers, _ = auth_headers
    node = upload_text(client, headers, "deleteme.txt", "some content here").json()
    usage_before = client.get("/api/files/usage", headers=headers).json()["used_bytes"]

    resp = client.delete(f"/api/files/{node['id']}", headers=headers)
    assert resp.status_code == 200

    usage_after = client.get("/api/files/usage", headers=headers).json()["used_bytes"]
    assert usage_after == usage_before - len("some content here")


def test_search_by_filename(client, auth_headers):
    headers, _ = auth_headers
    upload_text(client, headers, "findme_report.txt", "irrelevant body")
    resp = client.get("/api/files/search?q=findme", headers=headers)
    assert resp.status_code == 200
    assert any(i["name"] == "findme_report.txt" for i in resp.json())


def test_search_by_file_content_full_text(client, auth_headers):
    headers, _ = auth_headers
    upload_text(client, headers, "notes.txt", "this document mentions xylophone unusually")
    resp = client.get("/api/files/search?q=xylophone", headers=headers)
    assert resp.status_code == 200
    assert any(i["name"] == "notes.txt" for i in resp.json())


def test_sort_by_name_desc(client, auth_headers):
    headers, _ = auth_headers
    upload_text(client, headers, "aaa.txt", "a")
    upload_text(client, headers, "zzz.txt", "z")
    resp = client.get("/api/files?sort_by=name&order=desc", headers=headers)
    names = [i["name"] for i in resp.json()["items"]]
    assert names.index("zzz.txt") < names.index("aaa.txt")


def test_sort_by_size_asc(client, auth_headers):
    headers, _ = auth_headers
    upload_text(client, headers, "small.txt", "x")
    upload_text(client, headers, "large.txt", "x" * 500)
    resp = client.get("/api/files?sort_by=size&order=asc", headers=headers)
    names = [i["name"] for i in resp.json()["items"]]
    assert names.index("small.txt") < names.index("large.txt")
