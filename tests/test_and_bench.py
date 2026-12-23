"""
Foldback 自动化单元测试 + 500 文件真实沙箱压测 + RSS 内存采集脚本
同时提供一个可复用的真实感测试沙箱生成器，用于截取软件运行实拍图。
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import shutil
import sys
import time
import tracemalloc
from pathlib import Path

ROOT_PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_PROJECT))

from foldback.engine import FoldbackEngine  # noqa: E402


def build_realistic_downloads_sandbox(sandbox_dir: Path, total_files: int = 500, seed: int = 20261223) -> dict:
    """Create a realistic messy Windows Downloads folder with 500 diverse files."""
    if sandbox_dir.exists():
        shutil.rmtree(sandbox_dir)
    sandbox_dir.mkdir(parents=True, exist_ok=True)

    rng = random.Random(seed)
    now = time.time()
    day = 86400

    # Pre-seed an existing destination file to test conflict auto-renaming
    pre_conflict_dir = sandbox_dir / "文档与资料" / "2026-12" / "PDF"
    pre_conflict_dir.mkdir(parents=True, exist_ok=True)
    (pre_conflict_dir / "2026年终述职汇报.pdf").write_bytes(b"%PDF-1.4 EXISTING ORIGINAL FILE")

    created = {
        "duplicates": 0,
        "screenshots": 0,
        "stale_installers": 0,
        "fresh_installers": 0,
        "docs": 0,
        "archives": 0,
        "media": 0,
        "locked": 0,
        "unmatched": 0,
    }

    # 1) Guaranteed showcase files (for crisp realistic UI screenshots & conflict test)
    fixed_specs = [
        ("2026年终述职汇报.pdf", 2, 180 * 1024, "docs"),  # triggers conflict rename!
        ("Attention_Is_All_You_Need_精读笔记.pdf", 4, 240 * 1024, "docs"),
        ("毕业论文初稿_修改版(1).docx", 1, 95 * 1024, "duplicates"),
        ("期末复习重点_高数下(2).pdf", 3, 120 * 1024, "duplicates"),
        ("微信图片_20261221193044.png", 2, 160 * 1024, "screenshots"),
        ("Screenshot_2026-12-20_142210.png", 3, 210 * 1024, "screenshots"),
        ("Snipaste_2026-12-18_21-05-12.png", 5, 130 * 1024, "screenshots"),
        ("WeChatSetup_3.9.12.exe", 45, 512 * 1024, "stale_installers"),
        ("VSCodeUserSetup-x64-1.96.exe", 28, 420 * 1024, "stale_installers"),
        ("Python-3.14-installer.exe", 2, 310 * 1024, "fresh_installers"),  # < 14 days, unmatched!
        ("~$毕业论文初稿.docx", 0, 4 * 1024, "locked"),
        ("ubuntu-24.04-desktop.iso.crdownload", 0, 64 * 1024, "locked"),
        ("large_dataset_part2.zip.part", 0, 32 * 1024, "locked"),
        ("实验原始数据_12月汇总.xlsx", 6, 88 * 1024, "docs"),
        ("组会汇报_模型消融实验.pptx", 8, 320 * 1024, "docs"),
        ("开源项目源码备份.zip", 10, 256 * 1024, "archives"),
        ("实验室打卡记录.csv", 12, 24 * 1024, "docs"),
        ("2026_简历终稿_英文版.pdf", 5, 110 * 1024, "docs"),
        ("会议录音_1219.mp3", 4, 280 * 1024, "media"),
        ("海报封面素材.jpg", 7, 190 * 1024, "media"),
    ]

    def write_f(name: str, age_days: float, size_bytes: int, cat: str) -> None:
        p = sandbox_dir / name
        # Deterministic unique content so SHA-256 verification catches any silent mix-up
        payload = f"{name}|seed={seed}|cat={cat}|".encode("utf-8")
        repeat = (size_bytes // len(payload)) + 1
        p.write_bytes((payload * repeat)[:size_bytes])
        ts = now - age_days * day
        os.utime(p, (ts, ts))
        created[cat] += 1

    for name, age_d, sz, cat in fixed_specs:
        write_f(name, age_d, sz, cat)

    # 2) Fill remaining up to total_files
    rem = total_files - len(fixed_specs)
    doc_exts = ["pdf", "docx", "pptx", "xlsx", "csv", "md"]
    arc_exts = ["zip", "7z", "rar", "tar.gz"]
    media_exts = ["jpg", "png", "mp4", "mp3", "webp"]

    for i in range(rem):
        roll = rng.random()
        age_d = rng.uniform(0.5, 95.0)
        sz = rng.randint(4 * 1024, 96 * 1024)
        if roll < 0.08:
            ext = rng.choice(doc_exts + ["zip"])
            write_f(f"课程资料_{i:03d}({rng.randint(1,3)}).{ext}", age_d, sz, "duplicates")
        elif roll < 0.24:
            prefix = rng.choice(["微信图片_2026", "Screenshot_2026", "Snipaste_2026", "QQ截图2026"])
            write_f(f"{prefix}_{i:03d}.png", age_d, sz, "screenshots")
        elif roll < 0.34:
            ext = rng.choice(["exe", "msi"])
            age_inst = rng.uniform(16.0, 120.0)
            write_f(f"SoftwareSetup_v{i:03d}.{ext}", age_inst, sz, "stale_installers")
        elif roll < 0.37:
            write_f(f"FreshTool_{i:03d}.exe", rng.uniform(0.5, 10.0), sz, "fresh_installers")
        elif roll < 0.67:
            ext = rng.choice(doc_exts)
            write_f(f"文献资料_{i:03d}.{ext}", age_d, sz, "docs")
        elif roll < 0.79:
            ext = rng.choice(arc_exts)
            write_f(f"数据包归档_{i:03d}.{ext}", age_d, sz, "archives")
        elif roll < 0.94:
            ext = rng.choice(media_exts)
            write_f(f"素材文件_{i:03d}.{ext}", age_d, sz, "media")
        elif roll < 0.97:
            suf = rng.choice([".crdownload", ".tmp", ".part"])
            write_f(f"downloading_{i:03d}.bin{suf}", 0.05, 8192, "locked")
        else:
            write_f(f"notes_raw_{i:03d}.log", age_d, 4096, "unmatched")

    return created


def snapshot_tree_hashes(root: Path) -> dict[str, str]:
    """Full SHA-256 snapshot of every file relative path under root for zero-loss verification."""
    snap: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            rel = str(p.relative_to(root)).replace("\\", "/")
            snap[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return snap


def run_benchmark_and_tests() -> dict:
    bench_root = ROOT_PROJECT / "_bench_sandbox"
    data_dir = ROOT_PROJECT / "_bench_data"
    if data_dir.exists():
        shutil.rmtree(data_dir)

    categories = build_realistic_downloads_sandbox(bench_root, total_files=500)
    before_snap = snapshot_tree_hashes(bench_root)

    tracemalloc.start()
    engine = FoldbackEngine(data_dir)
    cfg = engine.load_config()
    cfg["watch_dir"] = str(bench_root)
    engine.save_config(cfg)

    # 1. Dry-run benchmark
    dry = engine.dry_run()
    assert dry["ok"], f"Dry-run failed: {dry}"
    assert dry["summary"]["total_top_files"] == 500
    assert dry["summary"]["conflict_renamed_count"] >= 1, "Expected conflict auto-rename to trigger"
    # Verify dry-run touched ZERO bytes on disk
    assert snapshot_tree_hashes(bench_root) == before_snap, "Dry-run modified disk!"

    # 2. Apply benchmark
    applied = engine.apply_plan(trigger_mode="manual")
    assert applied["ok"] and applied["batch_id"], f"Apply failed: {applied}"
    assert applied["moved"] == dry["summary"]["planned_count"]
    assert len(applied["failed"]) == 0

    # Verify locked files stayed untouched in root
    assert (bench_root / "~$毕业论文初稿.docx").exists()
    assert (bench_root / "ubuntu-24.04-desktop.iso.crdownload").exists()
    # Verify pre-existing file was NOT overwritten
    assert (bench_root / "文档与资料" / "2026-12" / "PDF" / "2026年终述职汇报.pdf").read_bytes() == b"%PDF-1.4 EXISTING ORIGINAL FILE"
    assert (bench_root / "文档与资料" / "2026-12" / "PDF" / "2026年终述职汇报 (1).pdf").exists()

    # Verify total unique content hashes preserved (zero data loss)
    after_apply_snap = snapshot_tree_hashes(bench_root)
    assert sorted(before_snap.values()) == sorted(after_apply_snap.values()), "File hash mismatch after apply!"

    # 3. Transactional Rollback ("Regret Pill") benchmark
    rolled = engine.rollback_batch(applied["batch_id"])
    assert rolled["ok"], f"Rollback failed: {rolled}"
    assert rolled["restored"] == applied["moved"]
    assert len(rolled["warnings"]) == 0, f"Unexpected rollback warnings: {rolled['warnings']}"

    # Verify 100% bit-for-bit identical restoration of entire directory tree
    after_rollback_snap = snapshot_tree_hashes(bench_root)
    assert after_rollback_snap == before_snap, "Directory tree after rollback does not match original byte-for-byte!"

    current_mem, peak_mem = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    report = {
        "total_top_files": 500,
        "categories": categories,
        "dry_run_ms": dry["summary"]["scan_ms"],
        "planned_count": dry["summary"]["planned_count"],
        "skipped_count": dry["summary"]["skipped_count"],
        "conflict_renamed_count": dry["summary"]["conflict_renamed_count"],
        "clean_ratio_pct": dry["summary"]["clean_ratio_pct"],
        "apply_moved": applied["moved"],
        "apply_ms": applied["duration_ms"],
        "total_bytes": applied["total_bytes"],
        "rollback_restored": rolled["restored"],
        "rollback_pruned_dirs": rolled["pruned_dirs"],
        "rollback_ms": rolled["duration_ms"],
        "peak_python_heap_mb": round(peak_mem / (1024 * 1024), 2),
        "sqlite_db_kb": round((data_dir / "foldback.db").stat().st_size / 1024, 1),
        "bit_exact_rollback_verified": True,
        "rule_breakdown": dry["summary"]["rule_breakdown"],
    }

    # Cleanup temp benchmark dirs
    shutil.rmtree(bench_root, ignore_errors=True)
    shutil.rmtree(data_dir, ignore_errors=True)
    return report


if __name__ == "__main__":
    res = run_benchmark_and_tests()
    print(json.dumps(res, ensure_ascii=False, indent=2))
