"""Foldback CLI & Local Web UI Launcher."""
from __future__ import annotations

import argparse
from foldback.server import run_server


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Foldback — Windows 本地优先文件自动整理器（带 SQLite 事务级一键后悔药）"
    )
    parser.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1）")
    parser.add_argument("--port", type=int, default=18420, help="监听端口（默认 18420）")
    parser.add_argument("--data-dir", default=None, help="配置与 SQLite 事务日志保存目录")
    parser.add_argument("--no-browser", action="store_true", help="启动时不自动打开浏览器")
    args = parser.parse_args()

    server = run_server(
        host=args.host,
        port=args.port,
        data_dir=args.data_dir,
        open_browser=not args.no_browser,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nFoldback 已安全退出。")
        server.shutdown()


if __name__ == "__main__":
    main()
