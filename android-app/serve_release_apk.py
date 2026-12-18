#!/usr/bin/env python3
"""Serve only the verified MA-RL v1.5.14 candidate APK with Android MIME metadata."""
import argparse
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

APK = Path(__file__).parent / "releases/v1.5.14/MA-RL-Agent-Hub-v1.5.14.apk"
FILENAME = "MA-RL-Agent-Hub-v1.5.14.apk"
MIME = "application/vnd.android.package-archive"


class ApkHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send_file(self, include_body):
        if urlsplit(self.path).path != "/" + FILENAME:
            self.send_error(404, "APK not found")
            return
        if not APK.is_file():
            self.send_error(404, "APK not found")
            return

        size = APK.stat().st_size
        start, end, status = 0, size - 1, 200
        range_header = self.headers.get("Range")
        if range_header:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header.strip())
            if not match:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            first, last = match.groups()
            if not first:
                suffix = int(last or "0")
                if suffix <= 0:
                    start = size
                else:
                    start = max(0, size - suffix)
            else:
                start = int(first)
                end = int(last) if last else size - 1
            if start >= size or end < start:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            end = min(end, size - 1)
            status = 206

        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", MIME)
        self.send_header("Content-Disposition", f'attachment; filename="{FILENAME}"')
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "public, max-age=3600")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if not include_body:
            return

        with APK.open("rb") as apk:
            apk.seek(start)
            remaining = length
            while remaining:
                chunk = apk.read(min(1024 * 1024, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def do_HEAD(self):
        self._send_file(False)

    def do_GET(self):
        self._send_file(True)

    def log_message(self, fmt, *args):
        print("apk-host: " + (fmt % args), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=18777)
    args = parser.parse_args()
    if not APK.is_file():
        raise SystemExit("Verified v1.5.14 APK is intentionally excluded from this source repository; supply the retained local artifact before serving it.")
    server = ThreadingHTTPServer(("0.0.0.0", args.port), ApkHandler)
    print(f"Serving {APK} on 0.0.0.0:{args.port} as {MIME}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
