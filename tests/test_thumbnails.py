import io
import time


def wait_for_thumbnail_status(client, headers, node_id, target_statuses, timeout=10):
    deadline = time.time() + timeout
    last_status = None
    while time.time() < deadline:
        listing = client.get("/api/files", headers=headers).json()
        match = next((i for i in listing["items"] if i["id"] == node_id), None)
        if match:
            last_status = match["thumbnail_status"]
            if last_status in target_statuses:
                return last_status
        time.sleep(0.2)
    return last_status


def wait_for_scan_status(client, headers, node_id, target_statuses, timeout=10):
    deadline = time.time() + timeout
    last_status = None
    while time.time() < deadline:
        listing = client.get("/api/files", headers=headers).json()
        match = next((i for i in listing["items"] if i["id"] == node_id), None)
        if match:
            last_status = match["scan_status"]
            if last_status in target_statuses:
                return last_status
        time.sleep(0.2)
    return last_status


def make_test_image_bytes():
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (800, 600), color=(120, 40, 200)).save(buf, "JPEG")
    buf.seek(0)
    return buf.read()


def make_test_pdf_bytes():
    import fitz
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Thumbnail test document")
    data = doc.tobytes()
    doc.close()
    return data


def test_image_thumbnail_generated_and_fetchable(client, auth_headers):
    """Thumbnail generation is gated behind malware scanning -- it only starts
    once the scan resolves clean, so this waits for the scan first."""
    headers, _ = auth_headers
    resp = client.post(
        "/api/files/upload", headers=headers,
        files={"file": ("photo.jpg", make_test_image_bytes(), "image/jpeg")},
    )
    node = resp.json()

    scan_status = wait_for_scan_status(client, headers, node["id"], {"clean", "infected", "error"})
    assert scan_status == "clean"

    status = wait_for_thumbnail_status(client, headers, node["id"], {"ready", "failed"})
    assert status == "ready"

    thumb = client.get(f"/api/files/{node['id']}/thumbnail", headers=headers)
    assert thumb.status_code == 200
    assert thumb.headers["content-type"] == "image/jpeg"

    from PIL import Image
    img = Image.open(io.BytesIO(thumb.content))
    assert img.format == "JPEG"
    assert max(img.size) <= 320  # bounded to the configured thumbnail size


def test_pdf_thumbnail_generated(client, auth_headers):
    headers, _ = auth_headers
    resp = client.post(
        "/api/files/upload", headers=headers,
        files={"file": ("doc.pdf", make_test_pdf_bytes(), "application/pdf")},
    )
    node = resp.json()

    status = wait_for_thumbnail_status(client, headers, node["id"], {"ready", "failed"})
    assert status == "ready"

    thumb = client.get(f"/api/files/{node['id']}/thumbnail", headers=headers)
    assert thumb.status_code == 200


def test_non_thumbnailable_file_stays_none(client, auth_headers):
    headers, _ = auth_headers
    resp = client.post(
        "/api/files/upload", headers=headers,
        files={"file": ("notes.txt", io.BytesIO(b"plain text"), "text/plain")},
    )
    node = resp.json()
    assert node["thumbnail_status"] == "none"

    thumb = client.get(f"/api/files/{node['id']}/thumbnail", headers=headers)
    assert thumb.status_code == 404


def test_thumbnail_not_available_before_ready(client, auth_headers):
    headers, _ = auth_headers
    resp = client.post(
        "/api/files/upload", headers=headers,
        files={"file": ("instant_check.jpg", make_test_image_bytes(), "image/jpeg")},
    )
    node = resp.json()
    # immediately after upload, before the background worker necessarily finishes,
    # the thumbnail endpoint must not error -- it should 404 until status is "ready"
    thumb = client.get(f"/api/files/{node['id']}/thumbnail", headers=headers)
    assert thumb.status_code in (200, 404)  # either already done, or correctly not-yet-available


def test_cannot_fetch_another_users_thumbnail(client, two_users):
    (headers_a, _), (headers_b, _) = two_users
    resp = client.post(
        "/api/files/upload", headers=headers_a,
        files={"file": ("alice_photo.jpg", make_test_image_bytes(), "image/jpeg")},
    )
    node = resp.json()
    wait_for_thumbnail_status(client, headers_a, node["id"], {"ready", "failed"})

    thumb = client.get(f"/api/files/{node['id']}/thumbnail", headers=headers_b)
    assert thumb.status_code == 404


def test_duplicate_of_image_reuses_thumbnail_immediately(client, auth_headers):
    headers, _ = auth_headers
    resp = client.post(
        "/api/files/upload", headers=headers,
        files={"file": ("original.jpg", make_test_image_bytes(), "image/jpeg")},
    )
    node = resp.json()
    wait_for_thumbnail_status(client, headers, node["id"], {"ready", "failed"})

    dup = client.post(f"/api/files/{node['id']}/duplicate", headers=headers, json={})
    assert dup.status_code == 200
    # identical content -> thumbnail should be ready immediately, not pending again
    assert dup.json()["thumbnail_status"] == "ready"

    thumb = client.get(f"/api/files/{dup.json()['id']}/thumbnail", headers=headers)
    assert thumb.status_code == 200
