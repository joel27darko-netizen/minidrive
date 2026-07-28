import io


def upload_text(client, headers, filename, content, parent_id=None):
    params = {"parent_id": parent_id} if parent_id else {}
    return client.post(
        "/api/files/upload", headers=headers, params=params,
        files={"file": (filename, io.BytesIO(content.encode()), "text/plain")},
    ).json()


def make_folder(client, headers, name, parent_id=None):
    return client.post("/api/files/folders", headers=headers, json={"name": name, "parent_id": parent_id}).json()


def test_share_folder_and_browse_publicly(client, auth_headers):
    headers, _ = auth_headers
    folder = make_folder(client, headers, "SharedProject")
    upload_text(client, headers, "readme.txt", "hello", parent_id=folder["id"])

    share = client.post(f"/api/shares/{folder['id']}", headers=headers, json={"expires_in_hours": 24})
    assert share.status_code == 200
    token = share.json()["token"]

    # metadata check, no auth
    meta = client.get(f"/api/public/share/{token}")
    assert meta.status_code == 200
    assert meta.json()["type"] == "folder"

    # browse the shared folder's top level, no auth
    browse = client.get(f"/api/public/share/{token}/browse")
    assert browse.status_code == 200
    body = browse.json()
    assert body["current"]["name"] == "SharedProject"
    assert [i["name"] for i in body["items"]] == ["readme.txt"]


def test_browse_into_nested_subfolder(client, auth_headers):
    headers, _ = auth_headers
    root = make_folder(client, headers, "Root")
    sub = make_folder(client, headers, "Sub", parent_id=root["id"])
    upload_text(client, headers, "nested.txt", "content", parent_id=sub["id"])

    token = client.post(f"/api/shares/{root['id']}", headers=headers, json={"expires_in_hours": 24}).json()["token"]

    browse = client.get(f"/api/public/share/{token}/browse?folder_id={sub['id']}")
    assert browse.status_code == 200
    body = browse.json()
    assert body["current"]["name"] == "Sub"
    assert [i["name"] for i in body["items"]] == ["nested.txt"]


def test_breadcrumbs_scoped_to_shared_subtree_only(client, auth_headers):
    """Breadcrumbs must never reveal the real folder structure above the shared
    root -- a public link shouldn't leak the sharer's private organization."""
    headers, _ = auth_headers
    secret_parent = make_folder(client, headers, "SecretParentFolder")
    shared_root = make_folder(client, headers, "SharedRoot", parent_id=secret_parent["id"])
    sub = make_folder(client, headers, "Sub", parent_id=shared_root["id"])

    token = client.post(f"/api/shares/{shared_root['id']}", headers=headers, json={"expires_in_hours": 24}).json()["token"]

    browse = client.get(f"/api/public/share/{token}/browse?folder_id={sub['id']}")
    names = [c["name"] for c in browse.json()["breadcrumbs"]]
    assert "SecretParentFolder" not in names
    assert names == ["SharedRoot", "Sub"]


def test_download_file_within_shared_folder(client, auth_headers):
    headers, _ = auth_headers
    folder = make_folder(client, headers, "Docs")
    node = upload_text(client, headers, "file.txt", "the actual content", parent_id=folder["id"])
    token = client.post(f"/api/shares/{folder['id']}", headers=headers, json={"expires_in_hours": 24}).json()["token"]

    resp = client.get(f"/api/public/share/{token}/download?node_id={node['id']}")
    assert resp.status_code == 200
    assert resp.content == b"the actual content"


def test_preview_file_within_shared_folder(client, auth_headers):
    headers, _ = auth_headers
    folder = make_folder(client, headers, "Docs")
    node = client.post(
        f"/api/files/upload?parent_id={folder['id']}", headers=headers,
        files={"file": ("photo.jpg", io.BytesIO(b"fake jpeg bytes"), "image/jpeg")},
    ).json()
    token = client.post(f"/api/shares/{folder['id']}", headers=headers, json={"expires_in_hours": 24}).json()["token"]

    resp = client.get(f"/api/public/share/{token}/preview?node_id={node['id']}")
    assert resp.status_code == 200
    assert resp.headers["content-disposition"] == "inline"


def test_cannot_use_folder_share_token_to_reach_files_outside_it(client, auth_headers):
    """The core security property of folder sharing: a share token for folder A
    must not be usable to browse/download anything outside folder A's subtree."""
    headers, _ = auth_headers
    shared_folder = make_folder(client, headers, "Shared")
    unrelated_folder = make_folder(client, headers, "Unrelated")
    outside_file = upload_text(client, headers, "secret.txt", "should not be reachable", parent_id=unrelated_folder["id"])

    token = client.post(f"/api/shares/{shared_folder['id']}", headers=headers, json={"expires_in_hours": 24}).json()["token"]

    # can't browse into the unrelated folder via this token
    browse = client.get(f"/api/public/share/{token}/browse?folder_id={unrelated_folder['id']}")
    assert browse.status_code == 404

    # can't download the outside file via this token either
    download = client.get(f"/api/public/share/{token}/download?node_id={outside_file['id']}")
    assert download.status_code == 404


def test_cannot_browse_a_file_share_as_a_folder(client, auth_headers):
    headers, _ = auth_headers
    node = upload_text(client, headers, "justafile.txt", "content")
    token = client.post(f"/api/shares/{node['id']}", headers=headers, json={"expires_in_hours": 24}).json()["token"]

    resp = client.get(f"/api/public/share/{token}/browse")
    assert resp.status_code == 400


def test_single_file_share_download_still_works_without_node_id(client, auth_headers):
    """Backwards compatibility: a plain file share (not a folder) should still
    work by omitting node_id entirely, exactly as before folder sharing existed."""
    headers, _ = auth_headers
    node = upload_text(client, headers, "solo.txt", "solo content")
    token = client.post(f"/api/shares/{node['id']}", headers=headers, json={"expires_in_hours": 24}).json()["token"]

    resp = client.get(f"/api/public/share/{token}/download")
    assert resp.status_code == 200
    assert resp.content == b"solo content"


def test_trashed_file_within_shared_folder_not_downloadable(client, auth_headers):
    headers, _ = auth_headers
    folder = make_folder(client, headers, "Docs")
    node = upload_text(client, headers, "file.txt", "content", parent_id=folder["id"])
    token = client.post(f"/api/shares/{folder['id']}", headers=headers, json={"expires_in_hours": 24}).json()["token"]

    client.post(f"/api/files/{node['id']}/trash", headers=headers)

    resp = client.get(f"/api/public/share/{token}/download?node_id={node['id']}")
    assert resp.status_code == 404


def test_infected_file_within_shared_folder_blocked(client, auth_headers):
    import time
    headers, _ = auth_headers
    folder = make_folder(client, headers, "Docs")
    eicar = b'X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*'
    node = client.post(
        f"/api/files/upload?parent_id={folder['id']}", headers=headers,
        files={"file": ("bad.txt", io.BytesIO(eicar), "text/plain")},
    ).json()

    deadline = time.time() + 10
    while time.time() < deadline:
        listing = client.get(f"/api/files?parent_id={folder['id']}", headers=headers).json()
        match = next((i for i in listing["items"] if i["id"] == node["id"]), None)
        if match and match["scan_status"] == "infected":
            break
        time.sleep(0.2)

    token = client.post(f"/api/shares/{folder['id']}", headers=headers, json={"expires_in_hours": 24}).json()["token"]
    resp = client.get(f"/api/public/share/{token}/download?node_id={node['id']}")
    assert resp.status_code == 403


def test_folder_share_respects_expiry(client, auth_headers):
    headers, _ = auth_headers
    folder = make_folder(client, headers, "Temp")
    # expires_in_hours must be > 0 per schema; simulate expiry by revoking instead,
    # since a real time-based expiry test would need to wait or mock the clock.
    share = client.post(f"/api/shares/{folder['id']}", headers=headers, json={"expires_in_hours": 24}).json()
    client.delete(f"/api/shares/{share['id']}", headers=headers)

    resp = client.get(f"/api/public/share/{share['token']}/browse")
    assert resp.status_code == 404


def test_can_share_folder_with_no_expiry(client, auth_headers):
    headers, _ = auth_headers
    folder = make_folder(client, headers, "Forever")
    resp = client.post(f"/api/shares/{folder['id']}", headers=headers, json={})
    assert resp.status_code == 200
