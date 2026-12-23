"""
启动真实 Foldback 本地服务 + 500 文件沙箱，通过 Playwright 实拍 4 张少数派文章高清界面图。
"""
from __future__ import annotations

import shutil
import sys
import threading
import time
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT_PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_PROJECT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from foldback.engine import FoldbackEngine  # noqa: E402
from foldback.server import run_server  # noqa: E402
from test_and_bench import build_realistic_downloads_sandbox  # noqa: E402

EDGE_PATH = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
OUT_DIR = ROOT_PROJECT / "article" / "images"


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    # Use a neutral public demo folder so screenshots never leak personal Windows username paths
    sandbox = Path(r"C:\Users\Public\Documents\Downloads_Test500")
    data_dir = ROOT_PROJECT / "_shot_data"
    if data_dir.exists():
        shutil.rmtree(data_dir)

    build_realistic_downloads_sandbox(sandbox, total_files=500, seed=20261223)

    # Add 3 high-visibility showcase files near top of alphabetical sort so Shot 1 shows all major rule types
    now = time.time()
    import os
    for fname, age_d, sz in [
        ("01_微信图片_20261221_课表截图.png", 2, 168 * 1024),
        ("02_ChromeSetup_old_installer.exe", 42, 480 * 1024),
        ("03_期末复习资料(1).pdf", 3, 215 * 1024),
    ]:
        fp = sandbox / fname
        fp.write_bytes(b"DEMO_CONTENT_" * (sz // 13))
        os.utime(fp, (now - age_d * 86400, now - age_d * 86400))

    # Pre-configure watch_dir to the realistic sandbox
    engine = FoldbackEngine(data_dir)
    cfg = engine.load_config()
    cfg["watch_dir"] = str(sandbox)
    engine.save_config(cfg)

    port = 18429
    server = run_server(host="127.0.0.1", port=port, data_dir=data_dir, open_browser=False)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    time.sleep(0.5)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=EDGE_PATH, headless=True)
            context = browser.new_context(
                viewport={"width": 1380, "height": 880},
                device_scale_factor=1.5,
            )
            page = context.new_page()
            page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
            page.wait_for_timeout(500)

            # Shot 1: Dry-Run Preview on 500 messy files
            p1 = OUT_DIR / "01_dryrun_preview.png"
            page.screenshot(path=str(p1), full_page=False)
            print(f"Shot 1 saved: {p1} ({p1.stat().st_size/1024:.1f} KB)")

            # Shot 2: Rules Engine tab
            page.click('button[data-tab="rules"]')
            page.wait_for_timeout(300)
            p2 = OUT_DIR / "02_rules_engine.png"
            page.screenshot(path=str(p2), full_page=False)
            print(f"Shot 2 saved: {p2} ({p2.stat().st_size/1024:.1f} KB)")

            # Execute real Apply on the 500-file sandbox, then view Undo History
            page.click('button[data-tab="dryrun"]')
            page.wait_for_timeout(200)
            page.click("#btn-apply")
            page.wait_for_selector("#banner.show", timeout=15000)
            page.wait_for_timeout(400)
            page.click('button[data-tab="history"]')
            page.wait_for_timeout(350)

            # Shot 3: After real apply -> SQLite Undo Log with Regret Pill button
            p3 = OUT_DIR / "03_undo_regret_pill.png"
            page.screenshot(path=str(p3), full_page=False)
            print(f"Shot 3 saved: {p3} ({p3.stat().st_size/1024:.1f} KB)")

            # Click the Regret Pill button and capture real rollback success banner
            page.click(".btn-amber")
            page.wait_for_selector("#banner.warn", timeout=15000)
            page.wait_for_timeout(400)
            p4 = OUT_DIR / "04_rollback_restored.png"
            page.screenshot(path=str(p4), full_page=False)
            print(f"Shot 4 saved: {p4} ({p4.stat().st_size/1024:.1f} KB)")

            browser.close()
    finally:
        server.shutdown()
        shutil.rmtree(sandbox, ignore_errors=True)
        shutil.rmtree(data_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
