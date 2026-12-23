"""
Foldback Core Engine — Local-First File Organizer with Transactional Undo.
Zero third-party dependencies (Python 3.10+ standard library only).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import time
import uuid
from dataclasses import dataclass, asdict
from datetime import datetime
from pathlib import Path
from typing import Any

# Built-in safety exclusions: never touch in-progress downloads or Office temp lock files
LOCKED_SUFFIXES = (".crdownload", ".part", ".tmp", ".downloading", ".aria2", ".opdownload")
LOCKED_PREFIXES = ("~$", ".~", ".DS_Store", "desktop.ini", "Thumbs.db")

DEFAULT_RULES: list[dict[str, Any]] = [
    {
        "id": "rule-duplicates",
        "name": "重复下载副本隔离",
        "enabled": True,
        "priority": 10,
        "match_mode": "ALL",
        "conditions": [
            {"field": "stem_regex", "value": r"\(\d+\)$"},
        ],
        "action": "move",
        "target_template": "_疑似重复副本/{name}",
        "description": "识别浏览器反复下载产生的 xxx(1).pdf / xxx(2).zip 副本，移入隔离区等待确认。",
    },
    {
        "id": "rule-screenshots",
        "name": "微信图片与截图按日期重命名归档",
        "enabled": True,
        "priority": 20,
        "match_mode": "ALL",
        "conditions": [
            {"field": "extension", "value": "png,jpg,jpeg,webp,bmp"},
            {"field": "name_regex", "value": r"(?i)(微信图片|wx_camera|screenshot|snipaste|屏幕截图|qq截图|pixpin)"},
        ],
        "action": "move",
        "target_template": "图片与截图/{year}-{month}/{date}_{stem}{ext}",
        "description": "自动识别微信/QQ/系统截图，按真实修改日期规范命名并归入对应年月目录。",
    },
    {
        "id": "rule-stale-installers",
        "name": "超 14 天吃灰安装包移入待清理区",
        "enabled": True,
        "priority": 30,
        "match_mode": "ALL",
        "conditions": [
            {"field": "extension", "value": "exe,msi,msix,iso,cab"},
            {"field": "age_days_gt", "value": 14},
        ],
        "action": "move",
        "target_template": "_待清理安装包/{year}-{month}/{name}",
        "description": "永不静默删除，将超过 14 天未动过的安装包集中归拢，方便定期安全释放 C 盘。",
    },
    {
        "id": "rule-docs-papers",
        "name": "文档、论文与课件按年月归档",
        "enabled": True,
        "priority": 40,
        "match_mode": "ALL",
        "conditions": [
            {"field": "extension", "value": "pdf,doc,docx,ppt,pptx,xls,xlsx,csv,md,epub"},
        ],
        "action": "move",
        "target_template": "文档与资料/{year}-{month}/{ext_upper}/{name}",
        "description": "把散落的 PDF、Word、PPT、Excel 按年月和类型自动折叠归档。",
    },
    {
        "id": "rule-archives",
        "name": "压缩包集中收纳",
        "enabled": True,
        "priority": 50,
        "match_mode": "ALL",
        "conditions": [
            {"field": "extension", "value": "zip,rar,7z,tar,gz,tgz"},
        ],
        "action": "move",
        "target_template": "压缩包归档/{year}-{month}/{name}",
        "description": "集中整理下载目录中的压缩包，避免根目录铺满杂项。",
    },
    {
        "id": "rule-media",
        "name": "音视频与常规图片收纳",
        "enabled": True,
        "priority": 60,
        "match_mode": "ALL",
        "conditions": [
            {"field": "extension", "value": "mp4,mkv,mov,mp3,wav,flac,png,jpg,jpeg,gif,svg,webp"},
        ],
        "action": "move",
        "target_template": "媒体素材/{year}-{month}/{name}",
        "description": "兜底整理非截图类图片、录音和视频文件。",
    },
]


@dataclass
class PlannedOp:
    src: str
    dst: str
    rel_src: str
    rel_dst: str
    rule_id: str
    rule_name: str
    size_bytes: int
    mtime: float
    conflict_renamed: bool = False


class FoldbackEngine:
    """Rule evaluator, safe file mover, and SQLite transactional undo manager."""

    def __init__(self, data_dir: str | Path) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "foldback.db"
        self.config_path = self.data_dir / "config.json"
        self._init_db()
        if not self.config_path.exists():
            self.save_config(self._default_config())

    def _default_config(self) -> dict[str, Any]:
        default_watch = str(Path.home() / "Downloads")
        return {
            "watch_dir": default_watch,
            "watch_enabled": False,
            "poll_interval_sec": 5,
            "rules": DEFAULT_RULES,
        }

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS batches (
                    batch_id TEXT PRIMARY KEY,
                    created_at REAL NOT NULL,
                    root_dir TEXT NOT NULL,
                    trigger_mode TEXT NOT NULL,
                    total_files INTEGER NOT NULL,
                    total_bytes INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'APPLIED',
                    rolled_back_at REAL,
                    duration_ms REAL NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS operations (
                    op_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    batch_id TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    rule_id TEXT NOT NULL,
                    rule_name TEXT NOT NULL,
                    src_path TEXT NOT NULL,
                    dst_path TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    sha256_head TEXT NOT NULL,
                    created_dirs TEXT NOT NULL DEFAULT '[]',
                    status TEXT NOT NULL DEFAULT 'APPLIED',
                    FOREIGN KEY (batch_id) REFERENCES batches(batch_id)
                );

                CREATE INDEX IF NOT EXISTS idx_ops_batch ON operations(batch_id, seq);
                """
            )

    def load_config(self) -> dict[str, Any]:
        if not self.config_path.exists():
            cfg = self._default_config()
            self.save_config(cfg)
            return cfg
        with open(self.config_path, "r", encoding="utf-8") as f:
            return json.load(f)

    def save_config(self, cfg: dict[str, Any]) -> None:
        tmp = self.config_path.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.config_path)

    @staticmethod
    def is_locked_or_hidden(entry: Path) -> bool:
        name = entry.name
        lower = name.lower()
        if any(lower.endswith(suf) for suf in LOCKED_SUFFIXES):
            return True
        if any(name.startswith(pre) for pre in LOCKED_PREFIXES):
            return True
        return False

    @staticmethod
    def quick_hash(path: Path, head_bytes: int = 65536) -> str:
        """Fast SHA-256 fingerprint of file head + size for rollback integrity verification."""
        h = hashlib.sha256()
        try:
            st = path.stat()
            h.update(str(st.st_size).encode("ascii"))
            with open(path, "rb") as f:
                h.update(f.read(head_bytes))
            return h.hexdigest()[:24]
        except OSError:
            return "unreadable"

    @staticmethod
    def _eval_condition(cond: dict[str, Any], path: Path, stat_res: os.stat_result, now_ts: float) -> bool:
        field = cond.get("field", "")
        val = cond.get("value", "")
        ext = path.suffix.lower().lstrip(".")
        stem = path.stem
        name = path.name
        size_mb = stat_res.st_size / (1024 * 1024)
        age_days = max(0.0, (now_ts - stat_res.st_mtime) / 86400.0)

        if field == "extension":
            exts = {x.strip().lower().lstrip(".") for x in str(val).split(",") if x.strip()}
            return ext in exts
        if field == "name_regex":
            try:
                return bool(re.search(str(val), name))
            except re.error:
                return False
        if field == "stem_regex":
            try:
                return bool(re.search(str(val), stem))
            except re.error:
                return False
        if field == "size_mb_gt":
            return size_mb > float(val)
        if field == "size_mb_lt":
            return size_mb < float(val)
        if field == "age_days_gt":
            return age_days > float(val)
        if field == "age_days_lt":
            return age_days < float(val)
        return False

    def _match_rule(self, rule: dict[str, Any], path: Path, stat_res: os.stat_result, now_ts: float) -> bool:
        if not rule.get("enabled", True):
            return False
        conditions = rule.get("conditions", [])
        if not conditions:
            return False
        results = [self._eval_condition(c, path, stat_res, now_ts) for c in conditions]
        mode = str(rule.get("match_mode", "ALL")).upper()
        return all(results) if mode == "ALL" else any(results)

    @staticmethod
    def _render_target(template: str, root_resolved: Path, path: Path, stat_res: os.stat_result) -> Path:
        dt = datetime.fromtimestamp(stat_res.st_mtime)
        ext = path.suffix
        ext_clean = ext.lstrip(".").lower() or "OTHER"
        stem = path.stem
        date_str = dt.strftime("%Y-%m-%d")
        rendered = template.format(
            name=path.name,
            stem=stem,
            ext=ext,
            ext_lower=ext_clean,
            ext_upper=ext_clean.upper(),
            year=dt.strftime("%Y"),
            month=dt.strftime("%m"),
            day=dt.strftime("%d"),
            date=date_str,
        )
        rendered = rendered.replace(f"{date_str}_{date_str}_", f"{date_str}_")
        # Pure in-memory normalization avoids expensive per-file NTFS resolve() syscalls on Windows
        root_str = str(root_resolved)
        cand_str = os.path.normpath(os.path.join(root_str, rendered))
        if os.path.commonpath([root_str, cand_str]) != root_str:
            raise ValueError(f"Unsafe target outside watch root: {cand_str}")
        return Path(cand_str)

    @staticmethod
    def _resolve_conflict(target: Path, reserved: set[str]) -> tuple[Path, bool]:
        """Never overwrite existing files or collide with another planned destination."""
        key = str(target).lower()
        if not target.exists() and key not in reserved:
            reserved.add(key)
            return target, False

        parent = target.parent
        stem = target.stem
        suffix = target.suffix
        idx = 1
        while True:
            alt = parent / f"{stem} ({idx}){suffix}"
            alt_key = str(alt).lower()
            if not alt.exists() and alt_key not in reserved:
                reserved.add(alt_key)
                return alt, True
            idx += 1

    def dry_run(self, root_dir: str | Path | None = None, rules: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """Scan top-level files in root_dir and compute exact move plan without modifying disk."""
        t0 = time.perf_counter()
        cfg = self.load_config()
        root = Path(root_dir or cfg["watch_dir"]).expanduser().resolve()
        active_rules = sorted(
            rules if rules is not None else cfg.get("rules", []),
            key=lambda r: int(r.get("priority", 100)),
        )

        if not root.exists() or not root.is_dir():
            return {
                "ok": False,
                "error": f"目录不存在或不可访问: {root}",
                "root_dir": str(root),
                "planned": [],
                "skipped": [],
                "summary": {},
            }

        now_ts = time.time()
        planned: list[PlannedOp] = []
        skipped: list[dict[str, Any]] = []
        reserved: set[str] = set()
        rule_counts: dict[str, int] = {}
        total_top_files = 0

        for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_file():
                continue
            total_top_files += 1
            if self.is_locked_or_hidden(entry):
                skipped.append({"name": entry.name, "reason": "受保护/下载中临时文件（安全跳过）"})
                continue

            try:
                st = entry.stat()
            except OSError:
                skipped.append({"name": entry.name, "reason": "文件被其他程序占用"})
                continue

            matched = None
            for rule in active_rules:
                if self._match_rule(rule, entry, st, now_ts):
                    matched = rule
                    break

            if not matched:
                skipped.append({"name": entry.name, "reason": "未命中任何启用规则"})
                continue

            entry_abs = root / entry.name
            raw_dst = self._render_target(matched["target_template"], root, entry, st)
            if str(raw_dst).lower() == str(entry_abs).lower():
                skipped.append({"name": entry.name, "reason": "已在目标位置"})
                continue

            final_dst, conflict_renamed = self._resolve_conflict(raw_dst, reserved)
            planned.append(
                PlannedOp(
                    src=str(entry_abs),
                    dst=str(final_dst),
                    rel_src=entry.name,
                    rel_dst=str(final_dst.relative_to(root)).replace("\\", "/"),
                    rule_id=matched["id"],
                    rule_name=matched["name"],
                    size_bytes=st.st_size,
                    mtime=st.st_mtime,
                    conflict_renamed=conflict_renamed,
                )
            )
            rule_counts[matched["name"]] = rule_counts.get(matched["name"], 0) + 1

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        total_bytes = sum(op.size_bytes for op in planned)
        clean_ratio = (len(planned) / total_top_files * 100.0) if total_top_files else 0.0

        return {
            "ok": True,
            "root_dir": str(root),
            "planned": [asdict(op) for op in planned],
            "skipped": skipped,
            "summary": {
                "total_top_files": total_top_files,
                "planned_count": len(planned),
                "skipped_count": len(skipped),
                "conflict_renamed_count": sum(1 for op in planned if op.conflict_renamed),
                "total_bytes": total_bytes,
                "clean_ratio_pct": round(clean_ratio, 1),
                "scan_ms": round(elapsed_ms, 2),
                "rule_breakdown": rule_counts,
            },
        }

    def apply_plan(self, root_dir: str | Path | None = None, trigger_mode: str = "manual") -> dict[str, Any]:
        """Execute planned moves safely and commit an atomic rollback journal to SQLite."""
        t0 = time.perf_counter()
        plan = self.dry_run(root_dir=root_dir)
        if not plan["ok"]:
            return plan

        ops = plan["planned"]
        if not ops:
            return {
                "ok": True,
                "batch_id": None,
                "moved": 0,
                "failed": [],
                "duration_ms": plan["summary"]["scan_ms"],
                "message": "当前目录没有需要整理的文件。",
            }

        batch_id = f"fb-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
        root = Path(plan["root_dir"]).resolve()
        moved_records: list[tuple[Any, ...]] = []
        failed: list[dict[str, str]] = []
        total_bytes = 0

        for idx, op in enumerate(ops):
            src = Path(op["src"])
            dst = Path(op["dst"])
            if not src.exists():
                failed.append({"file": op["rel_src"], "error": "源文件已不存在"})
                continue

            # Track which parent folders we freshly create so undo can clean them up cleanly
            created_dirs: list[str] = []
            cur = dst.parent
            to_create: list[Path] = []
            while cur != root and not cur.exists():
                to_create.append(cur)
                cur = cur.parent
            for folder in reversed(to_create):
                folder.mkdir(exist_ok=True)
                created_dirs.append(str(folder))

            # Final race-condition guard against overwriting
            if dst.exists():
                dst, _ = self._resolve_conflict(dst, set())

            head_hash = self.quick_hash(src)
            try:
                # shutil.move handles cross-drive moves cleanly where os.rename fails on Windows
                shutil.move(str(src), str(dst))
                total_bytes += op["size_bytes"]
                moved_records.append(
                    (
                        batch_id,
                        idx,
                        op["rule_id"],
                        op["rule_name"],
                        str(src),
                        str(dst),
                        op["size_bytes"],
                        head_hash,
                        json.dumps(created_dirs, ensure_ascii=False),
                        "APPLIED",
                    )
                )
            except OSError as exc:
                failed.append({"file": op["rel_src"], "error": str(exc)})

        duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        if moved_records:
            with self._conn() as conn:
                conn.execute(
                    """
                    INSERT INTO batches (batch_id, created_at, root_dir, trigger_mode, total_files, total_bytes, status, duration_ms)
                    VALUES (?, ?, ?, ?, ?, ?, 'APPLIED', ?)
                    """,
                    (batch_id, time.time(), str(root), trigger_mode, len(moved_records), total_bytes, duration_ms),
                )
                conn.executemany(
                    """
                    INSERT INTO operations (batch_id, seq, rule_id, rule_name, src_path, dst_path, size_bytes, sha256_head, created_dirs, status)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    moved_records,
                )

        return {
            "ok": True,
            "batch_id": batch_id if moved_records else None,
            "moved": len(moved_records),
            "total_bytes": total_bytes,
            "failed": failed,
            "duration_ms": duration_ms,
        }

    def rollback_batch(self, batch_id: str) -> dict[str, Any]:
        """Transactional 'Regret Pill' — restore every file in reverse order and prune empty created dirs."""
        t0 = time.perf_counter()
        with self._conn() as conn:
            batch = conn.execute("SELECT * FROM batches WHERE batch_id = ?", (batch_id,)).fetchone()
            if not batch:
                return {"ok": False, "error": f"未找到批次: {batch_id}"}
            if batch["status"] == "ROLLED_BACK":
                return {"ok": False, "error": "该批次已经撤回过，无需重复操作。"}
            rows = conn.execute(
                "SELECT * FROM operations WHERE batch_id = ? AND status = 'APPLIED' ORDER BY seq DESC",
                (batch_id,),
            ).fetchall()

        restored = 0
        warnings: list[dict[str, str]] = []
        dirs_to_prune: list[Path] = []
        restored_op_ids: list[int] = []

        for row in rows:
            src = Path(row["src_path"])
            dst = Path(row["dst_path"])
            if not dst.exists():
                warnings.append({"file": dst.name, "reason": "目标文件已被手动移动或删除，无法自动还原"})
                continue

            # Integrity check (warn if edited after move, still safely restore without overwrite)
            cur_hash = self.quick_hash(dst)
            if cur_hash != row["sha256_head"]:
                warnings.append({"file": dst.name, "reason": "文件归档后曾被修改，已保留修改版本并安全移回原处"})

            target_back = src
            if target_back.exists():
                target_back, _ = self._resolve_conflict(target_back, set())
                warnings.append({"file": dst.name, "reason": f"原位置已有同名新文件，已还原为 {target_back.name}"})

            try:
                target_back.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(dst), str(target_back))
                restored += 1
                restored_op_ids.append(row["op_id"])
                for d in json.loads(row["created_dirs"]):
                    dirs_to_prune.append(Path(d))
            except OSError as exc:
                warnings.append({"file": dst.name, "reason": f"还原失败: {exc}"})

        # Prune newly created folders deepest-first ONLY if completely empty
        pruned_dirs = 0
        unique_dirs = sorted({d.resolve() for d in dirs_to_prune}, key=lambda p: len(p.parts), reverse=True)
        for folder in unique_dirs:
            try:
                if folder.exists() and folder.is_dir() and not any(folder.iterdir()):
                    folder.rmdir()
                    pruned_dirs += 1
            except OSError:
                pass

        duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        with self._conn() as conn:
            if restored_op_ids:
                conn.executemany(
                    "UPDATE operations SET status = 'ROLLED_BACK' WHERE op_id = ?",
                    [(oid,) for oid in restored_op_ids],
                )
            new_status = "ROLLED_BACK" if restored == len(rows) else "PARTIAL_ROLLBACK"
            conn.execute(
                "UPDATE batches SET status = ?, rolled_back_at = ? WHERE batch_id = ?",
                (new_status, time.time(), batch_id),
            )

        return {
            "ok": True,
            "batch_id": batch_id,
            "restored": restored,
            "total": len(rows),
            "pruned_dirs": pruned_dirs,
            "warnings": warnings,
            "duration_ms": duration_ms,
        }

    def list_batches(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._conn() as conn:
            batches = conn.execute(
                "SELECT * FROM batches ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for b in batches:
                ops = conn.execute(
                    "SELECT rule_name, src_path, dst_path, size_bytes, status FROM operations WHERE batch_id = ? ORDER BY seq ASC LIMIT 8",
                    (b["batch_id"],),
                ).fetchall()
                item = dict(b)
                item["sample_ops"] = [
                    {
                        "rule_name": r["rule_name"],
                        "src_name": Path(r["src_path"]).name,
                        "dst_rel": str(Path(r["dst_path"]).relative_to(Path(b["root_dir"]))).replace("\\", "/")
                        if str(r["dst_path"]).startswith(str(b["root_dir"]))
                        else r["dst_path"],
                        "size_bytes": r["size_bytes"],
                        "status": r["status"],
                    }
                    for r in ops
                ]
                out.append(item)
            return out
