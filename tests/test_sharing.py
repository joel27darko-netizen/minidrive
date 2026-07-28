import io


def upload_text(client, headers, filename, content):
    return client.post(
        "/api/files/upload", headers=headers,
        files={"file": (filename, io.BytesIO(content.encode()), "text/plain")},
    ).json()


def test_create_share_and_access_publicly(client, auth_headers):
    headers, _ = auth_headers
    node = upload_text(client, headers, "shared.txt", "public content")

    share = client.post(f"/api/shares/{node['id']}", headers=headers, json={"expires_in_hours": 24})
    assert share.status_code == 200
    token = share.json()["token"]

    # no auth header here -- this is the point of a public share link
    public_resp = client.get(f"/api/public/share/{token}")
    assert public_resp.status_code == 200
    assert public_resp.json()["name"] == "shared.txt"


def test_public_download_returns_correct_bytes(client, auth_headers):
    headers, _ = auth_headers
    node = upload_text(client, headers, "dl.txt", "download me")
    token = client.post(f"/api/shares/{node['id']}", headers=headers, json={"expires_in_hours": 24}).json()["token"]

    resp = client.get(f"/api/public/share/{token}/download")
    assert resp.status_code == 200
    assert resp.content == b"download me"


def test_revoked_share_is_inaccessible(client, auth_headers):
    headers, _ = auth_headers
    node = upload_text(client, headers, "revokeme.txt", "content")
    share = client.post(f"/api/shares/{node['id']}", headers=headers, json={"expires_in_hours": 24}).json()

    revoke = client.delete(f"/api/shares/{share['id']}", headers=headers)
    assert revoke.status_code == 200

    resp = client.get(f"/api/public/share/{share['token']}")
    assert resp.status_code in (403, 404, 410)


def test_invalid_share_token_returns_404(client):
    resp = client.get("/api/public/share/not-a-real-token")
    assert resp.status_code == 404


def test_list_shares_for_node(client, auth_headers):
    headers, _ = auth_headers
    node = upload_text(client, headers, "multi.txt", "content")
    client.post(f"/api/shares/{node['id']}", headers=headers, json={"expires_in_hours": 24})

    resp = client.get(f"/api/shares/node/{node['id']}", headers=headers)
    assert resp.status_code == 200
    assert len(resp.json()) == 1
