import hashlib
import os


def test_chunked_upload_full_flow_small_file(client, auth_headers):
    headers, _ = auth_headers
    content = os.urandom(1024)  # smaller than one chunk

    init = client.post("/api/files/upload/init", headers=headers, json={
        "filename": "small.bin", "total_size": len(content), "content_type": "application/octet-stream",
    })
    assert init.status_code == 200
    body = init.json()
    upload_id = body["upload_id"]
    assert body["total_chunks"] == 1

    chunk_resp = client.put(
        f"/api/files/upload/{upload_id}/chunk/0", headers=headers, content=content,
    )
    assert chunk_resp.status_code == 200
    assert chunk_resp.json()["progress_percent"] == 100.0

    complete = client.post(f"/api/files/upload/{upload_id}/complete", headers=headers)
    assert complete.status_code == 200
    node = complete.json()
    assert node["size_bytes"] == len(content)

    downloaded = client.get(f"/api/files/{node['id']}/download", headers=headers)
    assert downloaded.content == content


def test_chunked_upload_multi_chunk_integrity(client, auth_headers):
    headers, _ = auth_headers
    content = os.urandom(9 * 1024 * 1024)  # spans multiple 4MB chunks

    init = client.post("/api/files/upload/init", headers=headers, json={
        "filename": "big.bin", "total_size": len(content), "content_type": "application/octet-stream",
    }).json()
    upload_id = init["upload_id"]
    chunk_size = init["chunk_size"]
    total_chunks = init["total_chunks"]
    assert total_chunks == 3  # 9MB / 4MB rounds up to 3

    for i in range(total_chunks):
        chunk = content[i * chunk_size:(i + 1) * chunk_size]
        resp = client.put(f"/api/files/upload/{upload_id}/chunk/{i}", headers=headers, content=chunk)
        assert resp.status_code == 200

    complete = client.post(f"/api/files/upload/{upload_id}/complete", headers=headers)
    assert complete.status_code == 200
    node = complete.json()

    downloaded = client.get(f"/api/files/{node['id']}/download", headers=headers)
    assert hashlib.sha256(downloaded.content).hexdigest() == hashlib.sha256(content).hexdigest()


def test_chunked_upload_status_tracks_received_chunks(client, auth_headers):
    headers, _ = auth_headers
    content = os.urandom(9 * 1024 * 1024)
    init = client.post("/api/files/upload/init", headers=headers, json={
        "filename": "status.bin", "total_size": len(content),
    }).json()
    upload_id = init["upload_id"]
    chunk_size = init["chunk_size"]

    client.put(f"/api/files/upload/{upload_id}/chunk/0", headers=headers, content=content[:chunk_size])

    status_resp = client.get(f"/api/files/upload/{upload_id}/status", headers=headers)
    assert status_resp.status_code == 200
    assert status_resp.json()["received_chunks"] == [0]
    assert status_resp.json()["status"] == "in_progress"


def test_resume_by_reinit_returns_same_session_and_keeps_progress(client, auth_headers):
    headers, _ = auth_headers
    content = os.urandom(9 * 1024 * 1024)

    init1 = client.post("/api/files/upload/init", headers=headers, json={
        "filename": "resume.bin", "total_size": len(content),
    }).json()
    upload_id_1 = init1["upload_id"]
    chunk_size = init1["chunk_size"]

    # simulate a dropped connection after only the first chunk succeeds
    client.put(f"/api/files/upload/{upload_id_1}/chunk/0", headers=headers, content=content[:chunk_size])

    # simulate the browser reloading and re-initiating the same upload
    init2 = client.post("/api/files/upload/init", headers=headers, json={
        "filename": "resume.bin", "total_size": len(content),
    }).json()

    assert init2["upload_id"] == upload_id_1  # same session reused, not a fresh one
    assert init2["received_chunks"] == [0]  # progress preserved

    # finish uploading only the missing chunks
    for i in [1, 2]:
        chunk = content[i * chunk_size:(i + 1) * chunk_size]
        client.put(f"/api/files/upload/{upload_id_1}/chunk/{i}", headers=headers, content=chunk)

    complete = client.post(f"/api/files/upload/{upload_id_1}/complete", headers=headers)
    assert complete.status_code == 200
    node = complete.json()
    downloaded = client.get(f"/api/files/{node['id']}/download", headers=headers)
    assert hashlib.sha256(downloaded.content).hexdigest() == hashlib.sha256(content).hexdigest()


def test_complete_fails_if_chunks_missing(client, auth_headers):
    headers, _ = auth_headers
    content = os.urandom(9 * 1024 * 1024)
    init = client.post("/api/files/upload/init", headers=headers, json={
        "filename": "incomplete.bin", "total_size": len(content),
    }).json()
    upload_id = init["upload_id"]
    chunk_size = init["chunk_size"]

    client.put(f"/api/files/upload/{upload_id}/chunk/0", headers=headers, content=content[:chunk_size])
    # chunks 1 and 2 never sent

    complete = client.post(f"/api/files/upload/{upload_id}/complete", headers=headers)
    assert complete.status_code == 400


def test_wrong_chunk_size_rejected(client, auth_headers):
    headers, _ = auth_headers
    init = client.post("/api/files/upload/init", headers=headers, json={
        "filename": "wrongsize.bin", "total_size": 5_000_000,
    }).json()
    upload_id = init["upload_id"]

    resp = client.put(f"/api/files/upload/{upload_id}/chunk/0", headers=headers, content=b"too short")
    assert resp.status_code == 400


def test_abort_upload_cleans_up_session(client, auth_headers):
    headers, _ = auth_headers
    init = client.post("/api/files/upload/init", headers=headers, json={
        "filename": "aborted.bin", "total_size": 1000,
    }).json()
    upload_id = init["upload_id"]

    resp = client.delete(f"/api/files/upload/{upload_id}", headers=headers)
    assert resp.status_code == 200

    status_resp = client.get(f"/api/files/upload/{upload_id}/status", headers=headers)
    assert status_resp.json()["status"] == "aborted"

    # can no longer upload chunks to an aborted session
    chunk_resp = client.put(f"/api/files/upload/{upload_id}/chunk/0", headers=headers, content=b"x" * 1000)
    assert chunk_resp.status_code == 400


def test_blocked_extension_rejected_at_init(client, auth_headers):
    headers, _ = auth_headers
    resp = client.post("/api/files/upload/init", headers=headers, json={
        "filename": "malware.exe", "total_size": 1000,
    })
    assert resp.status_code == 400


def test_chunked_upload_dedups_with_regular_upload(client, auth_headers):
    """The same content uploaded once via chunked and once via direct upload should
    still land on a single physical blob on disk."""
    headers, _ = auth_headers
    import os as _os
    content = (f"identical content shared across upload paths {_os.urandom(8).hex()} " * 100).encode()

    from app.core.config import settings

    def blob_count():
        return len([p for p in settings.STORAGE_ROOT.rglob("*") if p.is_file() and p.name != ".gitkeep"])

    before = blob_count()
    client.post(
        "/api/files/upload", headers=headers,
        files={"file": ("direct.bin", content, "application/octet-stream")},
    )
    after_direct = blob_count()
    assert after_direct == before + 1

    init = client.post("/api/files/upload/init", headers=headers, json={
        "filename": "chunked.bin", "total_size": len(content),
    }).json()
    upload_id = init["upload_id"]
    client.put(f"/api/files/upload/{upload_id}/chunk/0", headers=headers, content=content)
    client.post(f"/api/files/upload/{upload_id}/complete", headers=headers)

    after_chunked = blob_count()
    assert after_chunked == after_direct  # same content -> no new blob via the chunked path


def test_cannot_access_another_users_upload_session(client, two_users):
    (headers_a, _), (headers_b, _) = two_users
    init = client.post("/api/files/upload/init", headers=headers_a, json={
        "filename": "private.bin", "total_size": 1000,
    }).json()
    upload_id = init["upload_id"]

    resp = client.get(f"/api/files/upload/{upload_id}/status", headers=headers_b)
    assert resp.status_code == 404
