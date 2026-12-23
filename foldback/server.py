"""
Foldback Local HTTP Server + Lightweight Background Watch Thread.
Zero external dependencies (Python standard library http.server + threading).
"""
from __future__ import annotations

import json
import threading
import time
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .engine import FoldbackEngine


class WatchDaemon:
    """Low-overhead polling watcher for hands-free automatic organizing."""

    def __init__(self, engine: FoldbackEngine) -> None:
        self.engine = engine
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_run_at: float | None = None
        self.last_moved: int = 0

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="FoldbackWatcher")
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            cfg = self.engine.load_config()
            interval = max(2, int(cfg.get("poll_interval_sec", 5)))
            if cfg.get("watch_enabled"):
                res = self.engine.apply_plan(trigger_mode="auto_watch")
                self.last_run_at = time.time()
                if res.get("ok") and res.get("moved", 0) > 0:
                    self.last_moved = res["moved"]
            self._stop_event.wait(interval)


def make_handler(engine: FoldbackEngine, watcher: WatchDaemon, ui_path: Path):
    class FoldbackHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return  # Keep local terminal clean

        def _send_json(self, payload: dict[str, Any], code: int = HTTPStatus.OK) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0:
                return {}
            body = self.rfile.read(length).decode("utf-8")
            return json.loads(body)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path in ("/", "/index.html"):
                html = ui_path.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return

            if parsed.path == "/api/state":
                cfg = engine.load_config()
                self._send_json(
                    {
                        "ok": True,
                        "config": cfg,
                        "batches": engine.list_batches(limit=25),
                        "watcher": {
                            "enabled": bool(cfg.get("watch_enabled")),
                            "last_run_at": watcher.last_run_at,
                            "last_moved": watcher.last_moved,
                        },
                    }
                )
                return

            if parsed.path == "/api/dry-run":
                self._send_json(engine.dry_run())
                return

            self._send_json({"ok": False, "error": "Not found"}, code=HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            try:
                data = self._read_json()
            except json.JSONDecodeError:
                self._send_json({"ok": False, "error": "无效 JSON 请求"}, code=HTTPStatus.BAD_REQUEST)
                return

            if parsed.path == "/api/config":
                cfg = engine.load_config()
                if "watch_dir" in data:
                    cfg["watch_dir"] = str(data["watch_dir"]).strip()
                if "watch_enabled" in data:
                    cfg["watch_enabled"] = bool(data["watch_enabled"])
                if "poll_interval_sec" in data:
                    cfg["poll_interval_sec"] = max(2, int(data["poll_interval_sec"]))
                if "rules" in data and isinstance(data["rules"], list):
                    cfg["rules"] = data["rules"]
                engine.save_config(cfg)
                self._send_json({"ok": True, "config": cfg})
                return

            if parsed.path == "/api/dry-run":
                root_dir = data.get("watch_dir")
                self._send_json(engine.dry_run(root_dir=root_dir))
                return

            if parsed.path == "/api/apply":
                root_dir = data.get("watch_dir")
                res = engine.apply_plan(root_dir=root_dir, trigger_mode="manual")
                self._send_json(res)
                return

            if parsed.path == "/api/rollback":
                batch_id = str(data.get("batch_id", "")).strip()
                if not batch_id:
                    self._send_json({"ok": False, "error": "缺少 batch_id"}, code=HTTPStatus.BAD_REQUEST)
                    return
                self._send_json(engine.rollback_batch(batch_id))
                return

            self._send_json({"ok": False, "error": "Not found"}, code=HTTPStatus.NOT_FOUND)

    return FoldbackHandler


def run_server(
    host: str = "127.0.0.1",
    port: int = 18420,
    data_dir: str | Path | None = None,
    open_browser: bool = True,
) -> ThreadingHTTPServer:
    base_data = Path(data_dir) if data_dir else (Path.home() / ".foldback")
    engine = FoldbackEngine(base_data)
    watcher = WatchDaemon(engine)
    watcher.start()
    ui_path = Path(__file__).parent / "ui.html"
    handler_cls = make_handler(engine, watcher, ui_path)
    server = ThreadingHTTPServer((host, port), handler_cls)
    url = f"http://{host}:{port}"
    print(f"Foldback 已启动 -> {url}  (数据目录: {base_data})")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    return server
