"""Safe, bounded maintenance and health metrics for Escritura.

Business records and original documents are never deleted by this module.
Only expired sessions/rate-limit rows, expired reservation markers, stale
application-owned temporary files and old maintenance diagnostics are eligible.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
import threading
import time
import uuid
from contextlib import closing
from pathlib import Path

from performance_monitor import snapshot as request_snapshot

log = logging.getLogger(__name__)
HOUR = 60 * 60
DAY = 24 * HOUR
WEEK = 7 * DAY
MONTH = 30 * DAY
TEMP_RETENTION = DAY
DIAGNOSTIC_RETENTION = 365 * DAY


def _connect(database: str | Path, timeout: float = 5.0) -> sqlite3.Connection:
    conn = sqlite3.connect(str(Path(database).resolve()), timeout=timeout)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')}


def migrate(conn: sqlite3.Connection) -> None:
    """Additive schema migration; never rewrites or removes accounting records."""
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS ei_maintenance_runs (
        id TEXT PRIMARY KEY,
        trigger TEXT NOT NULL CHECK(trigger IN ('scheduled','manual','cli')),
        actor TEXT,
        started_at INTEGER NOT NULL,
        finished_at INTEGER,
        status TEXT NOT NULL CHECK(status IN ('running','completed','partial','failed')),
        summary_json TEXT NOT NULL DEFAULT '{}'
    );
    CREATE INDEX IF NOT EXISTS ei_maintenance_runs_time
        ON ei_maintenance_runs(started_at DESC);
    CREATE TABLE IF NOT EXISTS ei_maintenance_events (
        id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL REFERENCES ei_maintenance_runs(id) ON DELETE CASCADE,
        task TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('ok','warning','failed','skipped')),
        detail_json TEXT NOT NULL DEFAULT '{}',
        occurred_at INTEGER NOT NULL
    );
    CREATE INDEX IF NOT EXISTS ei_maintenance_events_run
        ON ei_maintenance_events(run_id, occurred_at);
    CREATE TABLE IF NOT EXISTS ei_maintenance_task_state (
        task TEXT PRIMARY KEY,
        last_run_at INTEGER NOT NULL,
        last_status TEXT NOT NULL
    );
    """)
    if "ei_balance863_batches" in _tables(conn):
        if "expired_at" not in _columns(conn, "ei_balance863_batches"):
            conn.execute("ALTER TABLE ei_balance863_batches ADD COLUMN expired_at INTEGER")
        if {"status", "expires"}.issubset(_columns(conn, "ei_balance863_batches")):
            conn.execute("CREATE INDEX IF NOT EXISTS ei_balance863_expiry ON ei_balance863_batches(status, expires)")

    # Indexes follow observed query patterns in the document, review, audit and
    # approval services. They are additive and use IF NOT EXISTS for safe reruns.
    index_specs = {
        "ei_documents_company_status_created": ("ei_statement_documents", ("company_id", "status", "created_at")),
        "ei_documents_company_bank_created": ("ei_statement_documents", ("company_id", "bank_id", "created_at")),
        "ei_documents_company_period": ("ei_statement_documents", ("company_id", "statement_start", "statement_end")),
        "ei_runs_document_method_started": ("ei_extraction_runs", ("document_id", "method", "started_at")),
        "ei_transactions_document_run_order": ("ei_extracted_transactions", ("document_id", "extraction_run_id", "source_order")),
        "ei_transactions_document_date": ("ei_extracted_transactions", ("document_id", "transaction_date", "source_order")),
        "ei_transactions_run_date": ("ei_extracted_transactions", ("extraction_run_id", "transaction_date", "source_order")),
        "ei_entry_lines_entry_side": ("ei_accounting_entry_lines", ("entry_id", "side", "line_order")),
        "ei_checkpoints_document_run": ("ei_balance_checkpoints", ("document_id", "extraction_run_id", "checkpoint_type")),
        "ei_issues_document_run_status": ("ei_extraction_issues", ("document_id", "extraction_run_id", "status", "severity")),
        "ei_entries_company_status_created": ("ei_accounting_entries", ("company_id", "decision_status", "created_at")),
        "ei_entries_company_bank_status": ("ei_accounting_entries", ("company_id", "bank_id", "decision_status")),
        "ei_audit_company_time": ("ei_audit_events", ("company_id", "occurred_at")),
        "ei_jobs_company_bank_created": ("jobs", ("company", "bank", "created")),
        "ei_legacy_audit_company_at": ("audit", ("company", "at")),
        "ei_rules_status_created": ("rules", ("status", "created")),
        "ei_rules_company_bank_status": ("rules", ("company", "bank", "status")),
        "ei_sessions_expiry": ("sessions", ("expires",)),
        "ei_login_limits_expiry": ("login_limits", ("expires",)),
    }
    existing_tables = _tables(conn)
    for name, (table, columns) in index_specs.items():
        if table in existing_tables and set(columns).issubset(_columns(conn, table)):
            cols = ",".join(f'"{c}"' for c in columns)
            conn.execute(f'CREATE INDEX IF NOT EXISTS "{name}" ON "{table}" ({cols})')

    # Slow weekly/monthly scans are staggered after installation. Startup already
    # runs quick_check and a verified backup in the official launcher.
    now = int(time.time())
    conn.execute("INSERT OR IGNORE INTO ei_maintenance_task_state(task,last_run_at,last_status) VALUES('weekly_integrity',?,'startup_preflight')", (now,))
    conn.execute("INSERT OR IGNORE INTO ei_maintenance_task_state(task,last_run_at,last_status) VALUES('weekly_checkpoint',?,'not_due')", (now,))
    conn.execute("INSERT OR IGNORE INTO ei_maintenance_task_state(task,last_run_at,last_status) VALUES('monthly_storage_audit',?,'not_due')", (now,))
    conn.execute("INSERT OR IGNORE INTO ei_maintenance_task_state(task,last_run_at,last_status) VALUES('monthly_diagnostics_retention',?,'not_due')", (now,))
    conn.execute("INSERT OR IGNORE INTO ei_maintenance_task_state(task,last_run_at,last_status) VALUES('monthly_rule_review',?,'not_due')", (now,))
    conn.execute("INSERT OR IGNORE INTO ei_maintenance_task_state(task,last_run_at,last_status) VALUES('monthly_log_rotation',?,'not_due')", (now,))


def _due(conn: sqlite3.Connection, task: str, interval: int, now: int, force: bool) -> bool:
    if force:
        return True
    row = conn.execute("SELECT last_run_at FROM ei_maintenance_task_state WHERE task=?", (task,)).fetchone()
    return row is None or now - int(row[0]) >= interval


def _mark_task(conn: sqlite3.Connection, task: str, now: int, status: str) -> None:
    conn.execute("""INSERT INTO ei_maintenance_task_state(task,last_run_at,last_status)
        VALUES(?,?,?) ON CONFLICT(task) DO UPDATE SET last_run_at=excluded.last_run_at,last_status=excluded.last_status""",
        (task, now, status))


def _event(conn: sqlite3.Connection, run_id: str, task: str, status: str, detail: dict, now: int) -> None:
    conn.execute("INSERT INTO ei_maintenance_events(id,run_id,task,status,detail_json,occurred_at) VALUES(?,?,?,?,?,?)",
                 (uuid.uuid4().hex, run_id, task, status, json.dumps(detail, ensure_ascii=False, sort_keys=True), now))


def _cleanup_temp(storage_root: str | Path, now: int, dry_run: bool = False) -> dict:
    root = Path(storage_root).expanduser().resolve()
    temp = root / ".tmp"
    result = {"scanned": 0, "eligible": 0, "removed": 0, "bytes_removed": 0, "skipped": 0, "retention_hours": 24}
    if not temp.exists():
        return result
    if temp.is_symlink() or not temp.is_dir():
        return {**result, "status": "unsafe_temp_directory_skipped"}
    cutoff = now - TEMP_RETENTION
    try:
        for candidate in temp.iterdir():
            try:
                if candidate.is_symlink() or not candidate.is_file():
                    result["skipped"] += 1
                    continue
                stat = candidate.stat(follow_symlinks=False)
                result["scanned"] += 1
                if int(stat.st_mtime) > cutoff:
                    continue
                result["eligible"] += 1
                if not dry_run:
                    candidate.unlink()
                    result["removed"] += 1
                    result["bytes_removed"] += int(stat.st_size)
            except FileNotFoundError:
                continue
            except OSError:
                result["skipped"] += 1
    except OSError:
        result["status"] = "temp_scan_failed"
    return result


def _expire_transients(conn: sqlite3.Connection, now: int, dry_run: bool = False) -> dict:
    if not dry_run:
        conn.execute("BEGIN IMMEDIATE")
    result = {"expired_reservations": 0, "expired_sessions": 0, "expired_login_limits": 0, "dry_run": bool(dry_run)}
    tables = _tables(conn)
    if "ei_balance863_batches" in tables and "expired_at" in _columns(conn, "ei_balance863_batches"):
        if dry_run:
            result["expired_reservations"] = conn.execute("SELECT count(*) FROM ei_balance863_batches WHERE status='reserved' AND expires<=? AND expired_at IS NULL", (now,)).fetchone()[0]
        else:
            cur = conn.execute("UPDATE ei_balance863_batches SET expired_at=expires WHERE status='reserved' AND expires<=? AND expired_at IS NULL", (now,))
            result["expired_reservations"] = cur.rowcount
    if "sessions" in tables and "expires" in _columns(conn, "sessions"):
        if dry_run:
            result["expired_sessions"] = conn.execute("SELECT count(*) FROM sessions WHERE expires<=?", (now,)).fetchone()[0]
        else:
            cur = conn.execute("DELETE FROM sessions WHERE expires<=?", (now,))
            result["expired_sessions"] = cur.rowcount
    if "login_limits" in tables and "expires" in _columns(conn, "login_limits"):
        if dry_run:
            result["expired_login_limits"] = conn.execute("SELECT count(*) FROM login_limits WHERE expires<=?", (now,)).fetchone()[0]
        else:
            cur = conn.execute("DELETE FROM login_limits WHERE expires<=?", (now,))
            result["expired_login_limits"] = cur.rowcount
    if not dry_run:
        conn.commit()
    return result


def _optimize(database: str | Path) -> dict:
    with closing(_connect(database, timeout=15)) as conn:
        rows = conn.execute("PRAGMA optimize").fetchall()
        return {"pragma": "optimize", "messages": [str(r[0]) for r in rows if r and r[0] is not None]}


def _integrity_check(database: str | Path) -> dict:
    uri = Path(database).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=30)) as conn:
        rows = [str(r[0]) for r in conn.execute("PRAGMA quick_check")]
    ok = rows == ["ok"]
    return {"ok": ok, "messages": rows[:10]}


def _checkpoint(database: str | Path) -> dict:
    with closing(_connect(database, timeout=15)) as conn:
        mode = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
        if mode != "wal":
            return {"journal_mode": mode, "checkpoint": "not_applicable"}
        row = conn.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()
        return {"journal_mode": mode, "busy": int(row[0]), "wal_frames": int(row[1]), "checkpointed_frames": int(row[2])}


def _storage_audit(database: str | Path, storage_root: str | Path) -> dict:
    from storage_audit import audit_document_storage
    uri = Path(database).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=30)) as conn:
        conn.row_factory = sqlite3.Row
        result = audit_document_storage(conn, storage_root)
    return {
        "referenced_files": result["referenced_files"],
        "stored_files": result["stored_files"],
        "orphaned_files": len(result["orphaned_files"]),
        "missing_files": len(result["missing_files"]),
        "temporary_files": len(result["temporary_files"]),
        "unsafe_references": len(result["unsafe_references"]),
        "unsafe_files": len(result["unsafe_files"]),
        "action": "report_only_no_files_deleted",
    }


def _rule_hygiene(conn: sqlite3.Connection, now: int) -> dict:
    tables = _tables(conn)
    if "rules" not in tables or not {"status", "created"}.issubset(_columns(conn, "rules")):
        return {"available": False, "review_only": True}
    from datetime import datetime, timezone
    cutoff = datetime.fromtimestamp(now - 180 * DAY, timezone.utc).isoformat()
    rows = conn.execute("SELECT status,count(*) FROM rules WHERE status IN ('inactive','deleted') AND created<? GROUP BY status", (cutoff,)).fetchall()
    counts = {str(r[0]): int(r[1]) for r in rows}
    active = int(conn.execute("SELECT count(*) FROM rules WHERE status='active'").fetchone()[0])
    return {"available": True, "active_rules": active, "inactive_older_180_days": counts.get("inactive", 0),
            "deleted_older_180_days": counts.get("deleted", 0), "action": "review_only_no_rules_changed"}


def _rotate_diagnostic_log(log_path: str | Path, max_bytes: int = 10 * 1024 * 1024, keep: int = 3) -> dict:
    path = Path(log_path).resolve()
    result = {"rotated": False, "current_bytes": path.stat().st_size if path.is_file() else 0, "max_bytes": max_bytes, "retained_copies": keep}
    if not path.is_file() or path.is_symlink() or result["current_bytes"] <= max_bytes:
        return result
    try:
        oldest = path.with_name(path.name + f".{keep}")
        oldest.unlink(missing_ok=True)
        for index in range(keep - 1, 0, -1):
            src = path.with_name(path.name + f".{index}")
            if src.is_file() and not src.is_symlink():
                src.replace(path.with_name(path.name + f".{index+1}"))
        path.replace(path.with_name(path.name + ".1"))
        path.touch(mode=0o600)
        result["rotated"] = True
        result["current_bytes"] = 0
    except OSError:
        result["rotation_failed"] = True
    return result


def _run_task(conn, run_id: str, task: str, now: int, fn, *, success_status: str = "ok", update_state: bool = True) -> tuple[str, dict]:
    try:
        detail = fn()
        status = success_status
        if task == "weekly_integrity" and not detail.get("ok"):
            status = "failed"
        elif task == "monthly_storage_audit" and any(detail.get(k, 0) for k in ("missing_files", "unsafe_references", "unsafe_files")):
            status = "warning"
        _event(conn, run_id, task, status, detail, now)
        if update_state and status in ("ok", "warning"):
            _mark_task(conn, task, now, status)
        conn.commit()
        return status, detail
    except Exception as exc:
        # Never store raw exception text: it can contain filesystem paths or identifiers.
        conn.rollback()
        detail = {"error_type": type(exc).__name__}
        _event(conn, run_id, task, "failed", detail, now)
        conn.commit()
        return "failed", detail


def _run_maintenance(database: str | Path, storage_root: str | Path, *, actor: str | None = None,
                    trigger: str = "scheduled", force: bool = False, dry_run: bool = False,
                    now: int | None = None) -> dict:
    if trigger not in ("scheduled", "manual", "cli"):
        raise ValueError("Gatilho de manutenção inválido.")
    stamp = int(time.time() if now is None else now)
    run_id = uuid.uuid4().hex
    summary: dict = {"dry_run": bool(dry_run), "tasks": {}, "retention": {"temporary_hours": 24, "maintenance_diagnostics_days": 365}}
    statuses: list[str] = []
    with closing(_connect(database, timeout=15)) as conn:
        conn.execute("INSERT INTO ei_maintenance_runs(id,trigger,actor,started_at,status,summary_json) VALUES(?,?,?,?,?,?)",
                     (run_id, trigger, actor, stamp, "running", "{}"))
        conn.commit()
        # Hourly housekeeping is bounded to app-owned ephemeral data.
        status, detail = _run_task(conn, run_id, "hourly_transients", stamp,
            lambda: _expire_transients(conn, stamp, dry_run=dry_run), update_state=not dry_run)
        statuses.append(status); summary["tasks"]["hourly_transients"] = {"status": status, **detail}
        status, detail = _run_task(conn, run_id, "hourly_temp_cleanup", stamp,
            lambda: _cleanup_temp(storage_root, stamp, dry_run=dry_run), update_state=not dry_run)
        statuses.append(status); summary["tasks"]["hourly_temp_cleanup"] = {"status": status, **detail}

        if dry_run:
            for task in ("daily_optimize", "weekly_checkpoint", "weekly_integrity", "monthly_storage_audit", "monthly_diagnostics_retention", "monthly_rule_review", "monthly_log_rotation"):
                summary["tasks"][task] = {"status": "dry_run_skipped"}
        else:
            if _due(conn, "daily_optimize", DAY, stamp, force):
                status, detail = _run_task(conn, run_id, "daily_optimize", stamp, lambda: _optimize(database))
                statuses.append(status); summary["tasks"]["daily_optimize"] = {"status": status, **detail}
            else:
                summary["tasks"]["daily_optimize"] = {"status": "not_due"}

            if _due(conn, "weekly_checkpoint", WEEK, stamp, force):
                status, detail = _run_task(conn, run_id, "weekly_checkpoint", stamp, lambda: _checkpoint(database))
                statuses.append(status); summary["tasks"]["weekly_checkpoint"] = {"status": status, **detail}
            else:
                summary["tasks"]["weekly_checkpoint"] = {"status": "not_due"}

            if _due(conn, "weekly_integrity", WEEK, stamp, force):
                status, detail = _run_task(conn, run_id, "weekly_integrity", stamp, lambda: _integrity_check(database))
                statuses.append(status); summary["tasks"]["weekly_integrity"] = {"status": status, **detail}
            else:
                summary["tasks"]["weekly_integrity"] = {"status": "not_due", "detail": "O preflight de inicialização já executa quick_check."}

            if _due(conn, "monthly_storage_audit", MONTH, stamp, force):
                status, detail = _run_task(conn, run_id, "monthly_storage_audit", stamp, lambda: _storage_audit(database, storage_root))
                statuses.append(status); summary["tasks"]["monthly_storage_audit"] = {"status": status, **detail}
            else:
                summary["tasks"]["monthly_storage_audit"] = {"status": "not_due"}

            if _due(conn, "monthly_diagnostics_retention", MONTH, stamp, force):
                def prune_diagnostics():
                    cutoff = stamp - DIAGNOSTIC_RETENTION
                    conn.execute("BEGIN IMMEDIATE")
                    old = [r[0] for r in conn.execute("SELECT id FROM ei_maintenance_runs WHERE started_at<? AND id!=?", (cutoff, run_id))]
                    for old_id in old:
                        conn.execute("DELETE FROM ei_maintenance_runs WHERE id=?", (old_id,))
                    conn.commit()
                    return {"runs_removed": len(old), "retention_days": 365}
                status, detail = _run_task(conn, run_id, "monthly_diagnostics_retention", stamp, prune_diagnostics)
                statuses.append(status); summary["tasks"]["monthly_diagnostics_retention"] = {"status": status, **detail}
            else:
                summary["tasks"]["monthly_diagnostics_retention"] = {"status": "not_due"}

            if _due(conn, "monthly_rule_review", MONTH, stamp, force):
                status, detail = _run_task(conn, run_id, "monthly_rule_review", stamp, lambda: _rule_hygiene(conn, stamp))
                statuses.append(status); summary["tasks"]["monthly_rule_review"] = {"status": status, **detail}
            else:
                summary["tasks"]["monthly_rule_review"] = {"status": "not_due"}

            if _due(conn, "monthly_log_rotation", MONTH, stamp, force):
                log_path = Path(__file__).resolve().parent / "diagnostico-instalacao.log"
                status, detail = _run_task(conn, run_id, "monthly_log_rotation", stamp, lambda: _rotate_diagnostic_log(log_path))
                statuses.append(status); summary["tasks"]["monthly_log_rotation"] = {"status": status, **detail}
            else:
                summary["tasks"]["monthly_log_rotation"] = {"status": "not_due"}

        # File compaction is deliberately not automatic. Report whether a
        # controlled offline VACUUM may be worth considering.
        metrics = database_metrics(database, storage_root)
        summary["metrics"] = metrics
        overall = "failed" if "failed" in statuses else "partial" if "warning" in statuses else "completed"
        conn.execute("UPDATE ei_maintenance_runs SET finished_at=?,status=?,summary_json=? WHERE id=?",
                     (stamp, overall, json.dumps(summary, ensure_ascii=False, sort_keys=True), run_id))
        conn.commit()
    return {"id": run_id, "status": overall, "summary": summary}



_RUN_LOCK = threading.Lock()


def run_maintenance(database: str | Path, storage_root: str | Path, *, actor: str | None = None,
                    trigger: str = "scheduled", force: bool = False, dry_run: bool = False,
                    now: int | None = None) -> dict:
    """Serialize scheduled and administrator-triggered maintenance in-process."""
    if not _RUN_LOCK.acquire(blocking=False):
        return {"id": None, "status": "skipped", "summary": {"reason": "maintenance_already_running"}}
    try:
        return _run_maintenance(database, storage_root, actor=actor, trigger=trigger,
                                 force=force, dry_run=dry_run, now=now)
    finally:
        _RUN_LOCK.release()


def database_metrics(database: str | Path, storage_root: str | Path | None = None) -> dict:
    db = Path(database).expanduser().resolve()
    wal = Path(str(db) + "-wal")
    shm = Path(str(db) + "-shm")
    result = {
        "database_bytes": db.stat().st_size if db.exists() else 0,
        "wal_bytes": wal.stat().st_size if wal.exists() else 0,
        "shm_bytes": shm.stat().st_size if shm.exists() else 0,
        "page_count": 0, "freelist_count": 0, "page_size": 0,
        "journal_mode": "unknown", "fragmentation_percent": 0.0,
        "disk_free_bytes": None, "temporary_files": 0, "temporary_bytes": 0,
    }
    if db.exists():
        uri = db.as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as conn:
            result["page_count"] = int(conn.execute("PRAGMA page_count").fetchone()[0])
            result["freelist_count"] = int(conn.execute("PRAGMA freelist_count").fetchone()[0])
            result["page_size"] = int(conn.execute("PRAGMA page_size").fetchone()[0])
            result["journal_mode"] = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
        pages = result["page_count"]
        result["fragmentation_percent"] = round((result["freelist_count"] / pages) * 100, 2) if pages else 0.0
    result["compact_recommended"] = bool(result["page_count"] >= 1000 and result["fragmentation_percent"] >= 20)
    try:
        result["disk_free_bytes"] = int(shutil.disk_usage(db.parent).free)
    except OSError:
        pass
    if storage_root is not None:
        temp = Path(storage_root).expanduser().resolve() / ".tmp"
        if temp.is_dir() and not temp.is_symlink():
            try:
                for p in temp.iterdir():
                    if p.is_file() and not p.is_symlink():
                        result["temporary_files"] += 1
                        result["temporary_bytes"] += p.stat(follow_symlinks=False).st_size
            except OSError:
                pass
    return result


def health_snapshot(database: str | Path, storage_root: str | Path, data_root: str | Path) -> dict:
    db = Path(database).resolve()
    metrics = database_metrics(db, storage_root)
    with closing(_connect(db, timeout=5)) as conn:
        latest = [dict(r) for r in conn.execute("SELECT id,trigger,actor,started_at,finished_at,status,summary_json FROM ei_maintenance_runs ORDER BY started_at DESC,id DESC LIMIT 12")]
        for row in latest:
            try: row["summary"] = json.loads(row.pop("summary_json"))
            except (TypeError, ValueError): row["summary"] = {}
        tasks = [dict(r) for r in conn.execute("SELECT task,last_run_at,last_status FROM ei_maintenance_task_state ORDER BY task")]
        schema = conn.execute("SELECT max(version) FROM schema_migrations").fetchone()[0]
    marker = Path(data_root).resolve() / ".escritura-backup-day"
    backup = {"marker_day": None, "target_exists": False}
    if marker.is_file() and not marker.is_symlink():
        try:
            payload = json.loads(marker.read_text(encoding="utf-8"))
            backup["marker_day"] = payload.get("day")
            target = Path(payload.get("path", "")).resolve()
            backup["target_exists"] = bool(payload.get("path")) and target.is_dir() and (target / "manifest.json").is_file()
        except (OSError, ValueError, TypeError):
            pass
    return {
        "schema_version": schema,
        "database": metrics,
        "backup": backup,
        "requests": request_snapshot(),
        "scheduler": scheduler_status(),
        "task_state": tasks,
        "recent_runs": latest,
        "schedule": {"hourly": ["expiração de reservas", "sessões e limites expirados", "arquivos temporários antigos"],
                     "daily": ["PRAGMA optimize"],
                     "weekly": ["quick_check", "WAL checkpoint PASSIVE"],
                     "monthly": ["auditoria de armazenamento", "revisão de regras inativas", "rotação de log", "retenção de diagnósticos"]},
        "policy": {
            "temporary_retention_hours": 24,
            "maintenance_diagnostics_retention_days": 365,
            "business_records_deleted": False,
            "original_documents_deleted": False,
            "orphaned_documents_auto_deleted": False,
            "vacuum_automatic": False,
        },
        "recommendations": [
            "VACUUM não é executado automaticamente; avalie somente em janela offline e após backup verificado.",
            "Arquivos órfãos são reportados, nunca apagados automaticamente.",
            "Histórico contábil, PDFs originais, aprovações e auditoria financeira são preservados.",
            "Regras inativas antigas são apenas sinalizadas para revisão; nenhuma regra ativa ou inativa é apagada automaticamente.",
            "O log de diagnóstico de instalação é rotacionado ao superar 10 MB, mantendo até três cópias.",
        ],
    }


_STOP = threading.Event()
_THREAD: threading.Thread | None = None
_THREAD_LOCK = threading.Lock()


def scheduler_status() -> dict:
    return {"enabled": os.environ.get("ESCRITURA_DISABLE_MAINTENANCE", "0") != "1",
            "running": bool(_THREAD and _THREAD.is_alive())}


def _scheduler_loop(database: str, storage_root: str) -> None:
    # Delay after server startup so imports and the first interactive requests
    # are not competing with maintenance work.
    while not _STOP.wait(60):
        try:
            run_maintenance(database, storage_root, trigger="scheduled")
        except Exception as exc:
            log.warning("Scheduled maintenance deferred: %s", type(exc).__name__)
        if _STOP.wait(HOUR - 60):
            break


def start_scheduler(database: str | Path, storage_root: str | Path) -> bool:
    global _THREAD
    if os.environ.get("ESCRITURA_DISABLE_MAINTENANCE", "0") == "1":
        return False
    with _THREAD_LOCK:
        if _THREAD and _THREAD.is_alive():
            return False
        _STOP.clear()
        _THREAD = threading.Thread(target=_scheduler_loop, args=(str(Path(database).resolve()), str(Path(storage_root).resolve())),
                                   name="escritura-maintenance", daemon=True)
        _THREAD.start()
        return True


def stop_scheduler() -> None:
    _STOP.set()
    thread = _THREAD
    if thread and thread.is_alive() and thread is not threading.current_thread():
        thread.join(timeout=5)
