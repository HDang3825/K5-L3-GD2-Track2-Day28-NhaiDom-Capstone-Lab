"""BẢN GIẢ LẬP API của pipeline/api.py, cho máy không đủ RAM chạy nhóm data.

Chỉ chạy qua profile `stub`. Số liệu ở đây là giả và không được dùng làm bằng chứng cho CP3.
"""
import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

VERSION = 7
PUBLICATION = {"gold_version": VERSION, "published_at": "2026-01-01T00:00:00+00:00", "cdc_delay": 1.5}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/health":
            return self.reply(200, {"status": "ok"})
        if self.headers.get("Authorization") != f"Bearer {os.environ['PIPELINE_TOKEN']}":
            return self.reply(401, {"detail": "thiếu token"})
        if match := re.fullmatch(r"/facts/(C-\d+)", url.path):
            if match[1] == "C-999404":
                return self.reply(404, {"detail": "không có"})
            return self.reply(200, {
                "gold_version": VERSION, "id": match[1], "display_name": "Công ty Giả Lập", "region": "Hà Nội",
                "segment": "sme", "status": "active", "credit_vnd": 300_000_000,
                "confirmed_orders": 3, "confirmed_total_vnd": 120_000_000, "open_requests": 1,
            })
        if url.path == "/gold/region_summary":
            return self.reply(200, {"gold_version": VERSION, "rows": [{"region": "Hà Nội", "confirmed_orders": 3, "confirmed_total_vnd": 120_000_000}]})
        if url.path == "/publication":
            return self.reply(200, PUBLICATION)
        if url.path == "/lineage/events":
            limit = int(parse_qs(url.query).get("limit", ["10"])[0])
            events = [{"eventType": "COMPLETE", "job": step, "rowCount": 1} for step in ("publish", "gold", "silver")]
            return self.reply(200, {"events": events[:limit]})
        return self.reply(404, {"detail": "không có"})

    def reply(self, status, body):
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
