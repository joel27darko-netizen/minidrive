import re
import unicodedata

MAX_NAME_LENGTH = 255

# Characters that have no business in a display name and are actively dangerous
# in filesystem paths (path separators, traversal) or HTTP headers (control chars,
# which could otherwise enable Content-Disposition header injection).
_CONTROL_CHARS = "".join(chr(c) for c in range(0, 32)) + chr(127)
_DISALLOWED_CHARS_RE = re.compile(r"[/\\" + re.escape(_CONTROL_CHARS) + r"]")
_LEADING_DOTS_RE = re.compile(r"^\.+")


def sanitize_filename(raw: str, fallback: str = "untitled") -> str:
    """
    Produces a safe display/storage name from arbitrary client-supplied input.

    This is defense in depth against two concrete risks:
    1. Path traversal: a name like '../../etc/passwd' must never be usable to
       escape STORAGE_ROOT when building filesystem paths from it.
    2. HTTP header injection: a name containing CR/LF could otherwise inject
       headers into a Content-Disposition response when the file is downloaded.

    Strategy: strip path separators and control characters entirely (rather than
    just rejecting the upload), so a merely-unusual name still uploads successfully
    with a cleaned-up version rather than a confusing hard failure.
    """
    if not raw:
        return fallback

    name = unicodedata.normalize("NFC", raw)
    name = _DISALLOWED_CHARS_RE.sub("", name)
    name = name.strip()
    # A name of only dots ('.', '..') would be ambiguous/dangerous as a path segment
    name = _LEADING_DOTS_RE.sub("", name) if name.strip(".") == "" else name
    name = name[:MAX_NAME_LENGTH]

    return name or fallback


def is_safe_path_component(name: str) -> bool:
    """True if `name` contains none of the characters sanitize_filename would strip."""
    return bool(name) and not _DISALLOWED_CHARS_RE.search(name) and name not in (".", "..")


# MIME types it's safe to render *inline* in the browser. Deliberately excludes
# text/html, application/xhtml+xml, and image/svg+xml -- all three can execute
# JavaScript when rendered directly (SVG can carry <script> even as an "image"),
# and the mime_type on a Node is client-supplied at upload time, not verified
# server-side. A file claiming to be "photo.jpg" but uploaded with content_type
# text/html must never be rendered inline on this origin, or it's stored XSS
# against whoever previews it (and against anonymous visitors, for shared links).
SAFE_INLINE_MIME_TYPES = {
    "image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp", "image/tiff",
    "application/pdf",
    "text/plain",
    "audio/mpeg", "audio/ogg", "audio/wav", "audio/webm",
    "video/mp4", "video/webm", "video/ogg",
}
