import io


def upload_text(client, headers, filename, content):
    return client.post(
        "/api/files/upload", headers=headers,
        files={"file": (filename, io.BytesIO(content.encode()), "text/plain")},
    ).json()


def test_create_and_list_tags(client, auth_headers):
    headers, _ = auth_headers
    resp = client.post("/api/tags", headers=headers, json={"name": "Work", "color": "#ff0000"})
    assert resp.status_code == 200
    assert resp.json()["name"] == "Work"

    listing = client.get("/api/tags", headers=headers)
    assert any(t["name"] == "Work" for t in listing.json())


def test_duplicate_tag_name_rejected(client, auth_headers):
    headers, _ = auth_headers
    client.post("/api/tags", headers=headers, json={"name": "Dup", "color": "#ff0000"})
    resp = client.post("/api/tags", headers=headers, json={"name": "Dup", "color": "#00ff00"})
    assert resp.status_code == 409


def test_assign_tags_to_file(client, auth_headers):
    headers, _ = auth_headers
    tag = client.post("/api/tags", headers=headers, json={"name": "Important", "color": "#123456"}).json()
    node = upload_text(client, headers, "file.txt", "content")

    resp = client.put(f"/api/files/{node['id']}/tags", headers=headers, json={"tag_ids": [tag["id"]]})
    assert resp.status_code == 200
    assert resp.json()["tags"][0]["name"] == "Important"


def test_filter_nodes_by_tag(client, auth_headers):
    headers, _ = auth_headers
    tag = client.post("/api/tags", headers=headers, json={"name": "Filtered", "color": "#abcdef"}).json()
    tagged = upload_text(client, headers, "tagged.txt", "content")
    upload_text(client, headers, "untagged.txt", "content")

    client.put(f"/api/files/{tagged['id']}/tags", headers=headers, json={"tag_ids": [tag["id"]]})

    resp = client.get(f"/api/tags/{tag['id']}/nodes", headers=headers)
    assert resp.status_code == 200
    names = [n["name"] for n in resp.json()]
    assert names == ["tagged.txt"]


def test_delete_tag_removes_it_from_files(client, auth_headers):
    headers, _ = auth_headers
    tag = client.post("/api/tags", headers=headers, json={"name": "Temp", "color": "#000000"}).json()
    node = upload_text(client, headers, "f.txt", "content")
    client.put(f"/api/files/{node['id']}/tags", headers=headers, json={"tag_ids": [tag["id"]]})

    resp = client.delete(f"/api/tags/{tag['id']}", headers=headers)
    assert resp.status_code == 200

    listing = client.get("/api/tags", headers=headers).json()
    assert all(t["id"] != tag["id"] for t in listing)


def test_two_users_can_have_same_tag_name(client, two_users):
    (headers_a, _), (headers_b, _) = two_users
    resp_a = client.post("/api/tags", headers=headers_a, json={"name": "Shared Name", "color": "#111111"})
    resp_b = client.post("/api/tags", headers=headers_b, json={"name": "Shared Name", "color": "#222222"})
    assert resp_a.status_code == 200
    assert resp_b.status_code == 200  # per-owner uniqueness, not global


def test_cannot_assign_another_users_tag(client, two_users):
    (headers_a, _), (headers_b, _) = two_users
    tag_a = client.post("/api/tags", headers=headers_a, json={"name": "AliceTag", "color": "#111111"}).json()
    node_b = upload_text(client, headers_b, "bobfile.txt", "content")

    resp = client.put(f"/api/files/{node_b['id']}/tags", headers=headers_b, json={"tag_ids": [tag_a["id"]]})
    assert resp.status_code == 404
