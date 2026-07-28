import logging
import socket
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from app.core.config import settings

logger = logging.getLogger("minidrive")

# The EICAR test string is the antivirus industry's official standard for testing
# AV integrations without using a real virus. It is NOT malware -- it's a plain
# ASCII string that every real antivirus product is specifically designed to
# detect, published by the European Institute for Computer Antivirus Research
# for exactly this purpose. Detecting it here is the correct, safe way to prove
# the scanning pipeline actually works end-to-end.
EICAR_SIGNATURE = b'X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*'

# Magic bytes for common executable formats, checked regardless of the file's
# extension or claimed content-type -- catches "totally-a-photo.jpg" that's
# actually a renamed Windows PE or Linux ELF binary.
EXECUTABLE_MAGIC_BYTES = {
    b"MZ": "Windows PE executable",
    b"\x7fELF": "Linux ELF executable",
    b"\xca\xfe\xba\xbe": "Mach-O / Java class (fat binary magic)",
    b"\xfe\xed\xfa\xce": "Mach-O executable (32-bit)",
    b"\xfe\xed\xfa\xcf": "Mach-O executable (64-bit)",
}

MAX_SCAN_READ_BYTES = 32 * 1024 * 1024  # cap how much we read into memory for heuristic scanning


@dataclass
class ScanResult:
    status: str  # "clean" | "infected" | "error"
    detail: Optional[str] = None
    engine: str = "heuristic"


class ScanProvider:
    def scan(self, file_path: Path) -> ScanResult:
        raise NotImplementedError


class HeuristicScanProvider(ScanProvider):
    """
    Zero-external-dependency scanner. Not a substitute for a real antivirus
    engine in production -- it's here so the scanning *pipeline* (async job,
    quarantine, blocked download/preview/share, dedup-aware verdict reuse) is
    genuinely exercised and testable without requiring a live ClamAV daemon
    with up-to-date virus definitions, which isn't realistic to depend on in
    a demo/CI environment.
    """

    def scan(self, file_path: Path) -> ScanResult:
        try:
            with open(file_path, "rb") as f:
                head = f.read(4096)
                if EICAR_SIGNATURE in head:
                    return ScanResult("infected", "EICAR-Test-Signature", engine="heuristic")

                for magic, label in EXECUTABLE_MAGIC_BYTES.items():
                    if head.startswith(magic):
                        return ScanResult("infected", f"Disguised executable ({label})", engine="heuristic")

                # EICAR can legitimately appear anywhere in a larger file (the
                # official test recommends checking the whole file, not just
                # the header), so scan the full content up to a sane cap.
                f.seek(0)
                remaining = MAX_SCAN_READ_BYTES
                chunk = f.read(min(1024 * 1024, remaining))
                buffer = head
                while chunk:
                    buffer += chunk
                    if EICAR_SIGNATURE in buffer:
                        return ScanResult("infected", "EICAR-Test-Signature", engine="heuristic")
                    buffer = buffer[-len(EICAR_SIGNATURE):]  # keep just enough overlap across chunk boundaries
                    remaining -= len(chunk)
                    if remaining <= 0:
                        break
                    chunk = f.read(min(1024 * 1024, remaining))

            return ScanResult("clean", None, engine="heuristic")
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"Heuristic scan failed for {file_path}: {exc}")
            return ScanResult("error", str(exc), engine="heuristic")


class ClamAVScanProvider(ScanProvider):
    """
    Talks to a local clamd daemon over TCP using clamd's INSTREAM protocol
    directly (no external Python dependency needed beyond the stdlib socket).
    Falls back to the heuristic scanner automatically if clamd isn't reachable
    when a scan actually runs, so a misconfigured/absent clamd doesn't silently
    skip scanning entirely -- it degrades to the always-available scanner
    instead, and logs a warning so the gap is visible in the logs.
    """

    def __init__(self):
        self._fallback = HeuristicScanProvider()

    def scan(self, file_path: Path) -> ScanResult:
        try:
            return self._scan_via_clamd(file_path)
        except (ConnectionRefusedError, socket.timeout, OSError) as exc:
            logger.warning(
                f"clamd unreachable at {settings.CLAMD_HOST}:{settings.CLAMD_PORT} ({exc}); "
                f"falling back to the heuristic scanner for this file."
            )
            return self._fallback.scan(file_path)

    def _scan_via_clamd(self, file_path: Path) -> ScanResult:
        with socket.create_connection((settings.CLAMD_HOST, settings.CLAMD_PORT), timeout=10) as sock:
            sock.sendall(b"zINSTREAM\0")
            with open(file_path, "rb") as f:
                while True:
                    chunk = f.read(8192)
                    if not chunk:
                        break
                    sock.sendall(len(chunk).to_bytes(4, "big") + chunk)
            sock.sendall((0).to_bytes(4, "big"))  # zero-length chunk terminates the stream

            response = b""
            while True:
                data = sock.recv(4096)
                if not data:
                    break
                response += data
                if b"\0" in response:
                    break

        text = response.decode("utf-8", errors="ignore").strip("\x00").strip()
        if text.endswith("OK"):
            return ScanResult("clean", None, engine="clamav")
        if "FOUND" in text:
            signature = text.split(":", 1)[-1].replace("FOUND", "").strip()
            return ScanResult("infected", signature or "malware detected", engine="clamav")
        return ScanResult("error", text or "unexpected clamd response", engine="clamav")


def get_active_scan_provider() -> ScanProvider:
    if settings.SCAN_PROVIDER == "clamav":
        return ClamAVScanProvider()
    return HeuristicScanProvider()
