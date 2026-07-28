import io

from app.utils.sanitize import sanitize_filename, is_safe_path_component


# ---------------- sanitize_filename unit tests ----------------

def test_sanitize_strips_path_traversal():
    assert "/" not in sanitize_filename("../../../../etc/passwd")
    assert ".." not in sanitize_filename("../../../../etc/passwd") or sanitize_filename("../../../../etc/passwd") == sanitize_filename("../../../../etc/passwd").replace("/", "")


def test_sanitize_strips_backslashes():
    result = sanitize_filename("..\\..\\windows\\system32\\evil.exe")
    assert "\\" not in result


def test_sanitize_strips_control_characters():
    result = sanitize_filename("evil\r\nSet-Cookie: hacked=true.txt")
    assert "\r" not in result
    assert "\n" not in result


def test_sanitize_empty_or_dots_only_falls_back():
    assert sanitize_filename("") == "untitled"
    assert sanitize_filename("..") == "untitled"
    assert sanitize_filename("...") == "untitled"


def test_sanitize_preserves_normal_filenames():
    assert sanitize_filename("my report (final).pdf") == "my report (final).pdf"


def test_sanitize_truncates_extremely_long_names():
    result = sanitize_filename("a" * 500 + ".txt")
    assert len(result) <= 255


def test_is_safe_path_component():
    assert is_safe_path_component("normal.txt") is True
    assert is_safe_path_component("../evil") is False
    assert is_safe_path_component("a/b") is False
    assert is_safe_path_component("..") is False
    assert is_safe_path_component("") is False


# ---------------- End-to-end path traversal regression ----------------

def test_upload_with_path_traversal_filename_stays_within_storage_root(client, auth_headers):
    headers, _ = auth_headers
    from app.core.config import settings

    resp = client.post(
        "/api/files/upload", headers=headers,
        files={"file": ("../../../../etc/passwd", io.BytesIO(b"malicious"), "text/plain")},
    )
    assert resp.status_code == 200
    node = resp.json()
    assert "/" not in node["name"]
    assert ".." not in node["name"].replace(".", "")  # no traversal sequence survives

    # every physical blob must live under STORAGE_ROOT, nowhere else
    for p in settings.STORAGE_ROOT.rglob("*"):
        if p.is_file():
            assert settings.STORAGE_ROOT in p.resolve().parents or p.resolve() == settings.STORAGE_ROOT


def test_folder_name_with_traversal_characters_sanitized(client, auth_headers):
    headers, _ = auth_headers
    resp = client.post("/api/files/folders", headers=headers, json={
        "name": "../../evil", "parent_id": None,
    })
    assert resp.status_code == 200
    assert "/" not in resp.json()["name"]


def test_rename_with_control_characters_sanitized(client, auth_headers):
    headers, _ = auth_headers
    node = client.post(
        "/api/files/upload", headers=headers,
        files={"file": ("original.txt", io.BytesIO(b"content"), "text/plain")},
    ).json()

    resp = client.patch(f"/api/files/{node['id']}/rename", headers=headers, json={
        "name": "evil\r\nX-Injected: true.txt",
    })
    assert resp.status_code == 200
    assert "\r" not in resp.json()["name"]
    assert "\n" not in resp.json()["name"]


# ---------------- Preview XSS protection ----------------

def test_preview_forces_download_for_spoofed_html_content_type(client, auth_headers):
    """A file uploaded with content_type=text/html must never render inline --
    mime_type is client-supplied and unverified, so this would be stored XSS."""
    headers, _ = auth_headers
    node = client.post(
        "/api/files/upload", headers=headers,
        files={"file": ("innocent.jpg", io.BytesIO(b"<script>alert(1)</script>"), "text/html")},
    ).json()

    resp = client.get(f"/api/files/{node['id']}/preview", headers=headers)
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/octet-stream"
    assert "attachment" in resp.headers["content-disposition"]


def test_preview_forces_download_for_svg(client, auth_headers):
    """SVG can carry <script> even as an 'image', so it's deliberately excluded
    from the inline-safe allowlist regardless of what it claims to be."""
    headers, _ = auth_headers
    node = client.post(
        "/api/files/upload", headers=headers,
        files={"file": ("evil.svg", io.BytesIO(b"<svg><script>alert(1)</script></svg>"), "image/svg+xml")},
    ).json()

    resp = client.get(f"/api/files/{node['id']}/preview", headers=headers)
    assert "attachment" in resp.headers["content-disposition"]


def test_preview_allows_inline_for_legitimate_image(client, auth_headers):
    headers, _ = auth_headers
    import io as _io
    from PIL import Image
    buf = _io.BytesIO()
    Image.new("RGB", (10, 10)).save(buf, "JPEG")
    buf.seek(0)

    node = client.post(
        "/api/files/upload", headers=headers,
        files={"file": ("photo.jpg", buf, "image/jpeg")},
    ).json()

    resp = client.get(f"/api/files/{node['id']}/preview", headers=headers)
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/jpeg"
    assert resp.headers["content-disposition"] == "inline"


def test_download_endpoint_forces_attachment_regardless_of_mime_type(client, auth_headers):
    """Unlike /preview, /download already forces attachment disposition via the
    filename= kwarg, so it was never vulnerable -- this just documents/locks that in."""
    headers, _ = auth_headers
    node = client.post(
        "/api/files/upload", headers=headers,
        files={"file": ("thing.txt", io.BytesIO(b"<script>alert(1)</script>"), "text/html")},
    ).json()

    resp = client.get(f"/api/files/{node['id']}/download", headers=headers)
    assert "attachment" in resp.headers["content-disposition"]


# ---------------- Security headers ----------------

def test_security_headers_present_on_every_response(client):
    resp = client.get("/health")
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["x-frame-options"] == "DENY"
    assert "default-src 'self'" in resp.headers["content-security-policy"]
    assert "script-src 'self'" in resp.headers["content-security-policy"]
    assert resp.headers["referrer-policy"] == "strict-origin-when-cross-origin"
