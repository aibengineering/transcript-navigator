"""Serve the stream transcript web UI with sections, segments, and source video.

Usage:
  .\\bin\\uv.exe run --managed-python --python 3.12 python src\\serve_ui.py
  .\\bin\\uv.exe run --managed-python --python 3.12 python src\\serve_ui.py --port 8765
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import re
import sys
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parent.parent  # project root (this file lives in src/)
WEB = ROOT / "web"
OUTPUTS = ROOT / "outputs"
AUDIO = ROOT / "audio"

OUTPUT_STEM = "stream_combined"
SECTIONS_PATH = OUTPUTS / "stream_combined.sections.json"
SEGMENTS_PATH = OUTPUTS / "stream_combined.segments.json"
MEDIA_PATH = OUTPUTS / "stream_combined.media.json"
MEDIA_DIRS = [ROOT / "inputs", ROOT / "videos"]

CHUNK = 1024 * 1024  # 1 MiB streaming chunks
RANGE_RE = re.compile(r"bytes=(\d*)-(\d*)")


def wav_duration(stem: str) -> float | None:
    path = AUDIO / f"{stem}.16k-mono.wav"
    if not path.is_file():
        return None
    with wave.open(str(path), "rb") as wav_file:
        return wav_file.getnframes() / float(wav_file.getframerate())


def find_media_path(filename: str) -> Path | None:
    """Find a configured media basename in the allowed media directories."""
    name = Path(filename).name
    if not name:
        return None
    for directory in MEDIA_DIRS:
        candidate = (directory / name).expanduser()
        if candidate.is_file():
            return candidate
    return None


def build_media_catalog() -> dict:
    """Build / refresh media catalog from media.json + local file discovery."""
    if MEDIA_PATH.is_file():
        try:
            doc = json.loads(MEDIA_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            doc = {}
    else:
        doc = {}

    parts = []
    offset = 0.0
    configured = doc.get("parts") or []
    if configured:
        for part in configured:
            filename = part.get("filename") or Path(part.get("url", "")).name
            path = find_media_path(filename)
            # Allow explicit path override in media.json
            if part.get("path"):
                path = Path(part["path"])
            duration = part.get("duration")
            if duration is None:
                duration = wav_duration(Path(filename).stem) or 0.0
            part_offset = part.get("offset")
            if part_offset is None:
                part_offset = offset
            exists = bool(path and path.is_file())
            parts.append(
                {
                    "id": part.get("id") or Path(filename).stem,
                    "label": part.get("label") or Path(filename).stem,
                    "filename": filename,
                    "url": f"/media/{filename}",
                    "offset": float(part_offset),
                    "duration": float(duration),
                    "available": exists,
                    "size_bytes": path.stat().st_size if exists else None,
                    "source_path": str(path) if path else None,
                }
            )
            offset = float(part_offset) + float(duration)
    else:
        for path in sorted({p for directory in MEDIA_DIRS if directory.is_dir() for p in directory.iterdir() if p.is_file()}):
            if path.suffix.lower() not in {".mp4", ".mov", ".mkv", ".webm", ".m4v"}:
                continue
            stem = path.stem
            duration = wav_duration(stem) or 0.0
            exists = path.is_file()
            parts.append(
                {
                    "id": stem,
                    "label": stem,
                    "filename": path.name,
                    "url": f"/media/{path.name}",
                    "offset": offset,
                    "duration": duration,
                    "available": exists,
                    "size_bytes": path.stat().st_size if exists else None,
                    "source_path": str(path),
                }
            )
            offset += duration

    return {
        "id": doc.get("id", "stream_combined"),
        "title": doc.get("title", "Stream"),
        "parts": parts,
        "total_duration": parts[-1]["offset"] + parts[-1]["duration"] if parts else 0.0,
        "available": any(p["available"] for p in parts),
    }


def resolve_media_file(filename: str) -> Path | None:
    """Map a basename to an allowed video path (no path traversal)."""
    name = Path(unquote(filename)).name
    if not name or name != filename.replace("\\", "/").split("/")[-1]:
        return None
    if ".." in name or "/" in name or "\\" in name:
        return None

    catalog: dict[str, Path] = {}
    found = find_media_path(name)
    if found:
        catalog[name] = found
    if MEDIA_PATH.is_file():
        try:
            doc = json.loads(MEDIA_PATH.read_text(encoding="utf-8"))
            for part in doc.get("parts") or []:
                fname = part.get("filename") or Path(part.get("url", "")).name
                if part.get("path"):
                    catalog[fname] = Path(part["path"])
                elif fname == name:
                    path = find_media_path(fname)
                    if path:
                        catalog[fname] = path
        except json.JSONDecodeError:
            pass

    path = catalog.get(name)
    if path and path.is_file():
        return path.resolve()
    return None


class Handler(BaseHTTPRequestHandler):
    server_version = "ParakeetUI/0.2"
    protocol_version = "HTTP/1.1"

    def handle(self) -> None:
        try:
            super().handle()
        except ConnectionAbortedError:
            pass

    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send_headers(
        self,
        code: int,
        content_type: str,
        length: int | None = None,
        extra: dict[str, str] | None = None,
    ) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-store")
        if extra:
            for key, value in extra.items():
                self.send_header(key, value)
        self.end_headers()

    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self._send_headers(code, content_type, length=len(body))
        self.wfile.write(body)

    def _send_json(self, code: int, payload: object) -> None:
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self._send(code, body, "application/json; charset=utf-8")

    def _send_file(self, path: Path) -> None:
        if not path.is_file():
            self._send(404, b"Not found", "text/plain; charset=utf-8")
            return
        data = path.read_bytes()
        ctype, _ = mimetypes.guess_type(str(path))
        if path.suffix == ".js":
            ctype = "text/javascript; charset=utf-8"
        elif path.suffix == ".css":
            ctype = "text/css; charset=utf-8"
        elif path.suffix == ".html":
            ctype = "text/html; charset=utf-8"
        elif not ctype:
            ctype = "application/octet-stream"
        elif "charset" not in ctype and ctype.startswith("text/"):
            ctype = f"{ctype}; charset=utf-8"
        self._send(200, data, ctype)

    def _send_media(self, path: Path) -> None:
        """Stream video with HTTP Range support (required for seeking)."""
        file_size = path.stat().st_size
        ctype, _ = mimetypes.guess_type(str(path))
        if not ctype:
            ctype = "video/mp4" if path.suffix.lower() == ".mp4" else "application/octet-stream"

        range_header = self.headers.get("Range")
        if not range_header:
            self._send_headers(
                200,
                ctype,
                length=file_size,
                extra={"Content-Length": str(file_size)},
            )
            with path.open("rb") as handle:
                while True:
                    chunk = handle.read(CHUNK)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
            return

        match = RANGE_RE.fullmatch(range_header.strip())
        if not match:
            self._send_headers(416, "text/plain; charset=utf-8", length=0, extra={"Content-Range": f"bytes */{file_size}"})
            return

        start_s, end_s = match.group(1), match.group(2)
        start = int(start_s) if start_s else 0
        end = int(end_s) if end_s else file_size - 1
        if end_s == "" and start_s:
            end = file_size - 1
        if start_s == "" and end_s:
            # suffix range: last N bytes
            suffix = int(end_s)
            start = max(0, file_size - suffix)
            end = file_size - 1

        if start >= file_size or end >= file_size or start > end:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{file_size}")
            self.end_headers()
            return

        length = end - start + 1
        self.send_response(206)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "public, max-age=3600")
        self.end_headers()

        with path.open("rb") as handle:
            handle.seek(start)
            remaining = length
            while remaining > 0:
                chunk = handle.read(min(CHUNK, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def do_HEAD(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path.startswith("/media/"):
            filename = unquote(parsed.path[len("/media/") :])
            path = resolve_media_file(filename)
            if not path:
                self.send_response(404)
                self.end_headers()
                return
            ctype, _ = mimetypes.guess_type(str(path))
            ctype = ctype or "video/mp4"
            size = path.stat().st_size
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(size))
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()
            return
        self.do_GET()

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path

        if path in {"/", "/index.html"}:
            self._send_file(WEB / "index.html")
            return

        if path == "/api/sections":
            if not SECTIONS_PATH.is_file():
                self._send_json(404, {"error": f"missing {SECTIONS_PATH.name}"})
                return
            self._send_json(200, json.loads(SECTIONS_PATH.read_text(encoding="utf-8")))
            return

        if path == "/api/segments":
            if not SEGMENTS_PATH.is_file():
                self._send_json(404, {"error": f"missing {SEGMENTS_PATH.name}"})
                return
            self._send_json(200, json.loads(SEGMENTS_PATH.read_text(encoding="utf-8")))
            return

        if path == "/api/media":
            self._send_json(200, build_media_catalog())
            return

        if path == "/api/health":
            media = build_media_catalog()
            self._send_json(
                200,
                {
                    "ok": True,
                    "sections": SECTIONS_PATH.is_file(),
                    "segments": SEGMENTS_PATH.is_file(),
                    "media": media["available"],
                    "media_parts": [
                        {"id": p["id"], "available": p["available"], "size_bytes": p["size_bytes"]}
                        for p in media["parts"]
                    ],
                },
            )
            return

        if path.startswith("/media/"):
            filename = unquote(path[len("/media/") :])
            media_path = resolve_media_file(filename)
            if not media_path:
                self._send(404, b"Media not found", "text/plain; charset=utf-8")
                return
            try:
                self._send_media(media_path)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return

        if path.startswith("/static/"):
            rel = path[len("/static/") :]
            candidate = (WEB / rel).resolve()
            if not str(candidate).startswith(str(WEB.resolve())):
                self._send(403, b"Forbidden", "text/plain; charset=utf-8")
                return
            self._send_file(candidate)
            return

        self._send(404, b"Not found", "text/plain; charset=utf-8")


def main() -> None:
    global OUTPUTS, AUDIO, OUTPUT_STEM, SECTIONS_PATH, SEGMENTS_PATH, MEDIA_PATH, MEDIA_DIRS

    parser = argparse.ArgumentParser(description="Serve the Parakeet stream transcript UI")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--output-dir", default=str(OUTPUTS), help="Directory containing transcript JSON outputs.")
    parser.add_argument("--audio-dir", default=str(AUDIO), help="Directory containing extracted WAV files.")
    parser.add_argument("--output-stem", default=OUTPUT_STEM, help="Combined transcript stem to load.")
    parser.add_argument(
        "--media-dir",
        action="append",
        default=[],
        help="Directory containing source videos. Can be passed more than once.",
    )
    args = parser.parse_args()

    OUTPUTS = Path(args.output_dir)
    AUDIO = Path(args.audio_dir)
    OUTPUT_STEM = args.output_stem
    SECTIONS_PATH = OUTPUTS / f"{OUTPUT_STEM}.sections.json"
    SEGMENTS_PATH = OUTPUTS / f"{OUTPUT_STEM}.segments.json"
    MEDIA_PATH = OUTPUTS / f"{OUTPUT_STEM}.media.json"
    MEDIA_DIRS = [Path(path).expanduser() for path in args.media_dir] or MEDIA_DIRS

    if not SECTIONS_PATH.is_file():
        print(f"Warning: sections file not found at {SECTIONS_PATH}", file=sys.stderr)
    if not SEGMENTS_PATH.is_file():
        print(f"Warning: segments file not found at {SEGMENTS_PATH}", file=sys.stderr)

    media = build_media_catalog()
    for part in media["parts"]:
        status = "OK" if part["available"] else "MISSING"
        size = f"{part['size_bytes'] / (1024**3):.2f} GB" if part["size_bytes"] else "—"
        print(f"  media [{status}] {part['filename']}  {size}  offset={part['offset']:.1f}s")

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    url = f"http://{args.host}:{args.port}/"
    print(f"Stream transcript UI: {url}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
