"""
Daily log management, plain-English diary, end-of-day summaries, and 7-day zip archiving.

Layout under brain_lock.get_data_dir():
  - logs/debug-YYYY-MM-DD.log : technical log (same format as legacy ik_agent.log, rolls at midnight)
  - logs/YYYY-MM-DD.log       : plain-English diary + daily summary blocks
  - photos/YYYY-MM-DD/        : event screenshots & crops
  - archive/YYYY-MM-DD.zip    : verified archives of days older than 7 days
"""

from __future__ import annotations

import datetime
import logging
import os
import re
import sys
import threading
import time
import zipfile
from typing import Any, Callable


def _resolve_data_dir() -> str:
    """Resolves writable runtime data dir via brain_lock.get_data_dir() with pure-stdlib fallback."""
    try:
        from brain_lock import get_data_dir as _bl_get_data_dir

        return _bl_get_data_dir()
    except Exception:
        if getattr(sys, "frozen", False):
            if os.name == "nt":
                base = os.environ.get("APPDATA") or os.path.expanduser("~")
                data_dir = os.path.join(base, "IK-Agent")
            else:
                data_dir = os.path.join(os.path.expanduser("~"), ".ik-agent")
            os.makedirs(data_dir, exist_ok=True)
            return data_dir
        return os.path.dirname(os.path.abspath(__file__))

_DIARY_LOCK = threading.Lock()
_ARCHIVE_LOCK = threading.Lock()
_LEARNED_DEDUPE_LOCK = threading.Lock()
_LEARNED_RECENT: dict[str, float] = {}

_logger = logging.getLogger("IKDataStore")

_DATE_DIARY_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.log$")
_DATE_DEBUG_RE = re.compile(r"^debug-(\d{4}-\d{2}-\d{2})\.log$")
_DATE_DIR_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})$")

_DIARY_SCRUB_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"gh[pousr]_[A-Za-z0-9_]{12,}"), "[REDACTED]"),
    (re.compile(r"github_pat_[A-Za-z0-9_]{16,}"), "[REDACTED]"),
    (re.compile(r"bot\d{5,}:[A-Za-z0-9_-]{16,}"), "[REDACTED]"),
    (
        re.compile(r"""https://(?:canary\.|ptb\.)?discord(?:app)?\.com/api/webhooks/[^\s"']+"""),
        "[REDACTED_WEBHOOK]",
    ),
    (
        re.compile(r"""(Authorization:\s*(?:Bearer|token)\s+)[^\s"']+""", re.IGNORECASE),
        r"\1[REDACTED]",
    ),
    (
        re.compile(r"""(\b(?:password|passwd|secret|token|api_key)\s*[=:]\s*)[^\s,;]+""", re.IGNORECASE),
        r"\1[REDACTED]",
    ),
)


def _to_datetime(now: datetime.datetime | datetime.date | float | int | None = None) -> datetime.datetime:
    if now is None:
        return datetime.datetime.now()
    if isinstance(now, datetime.datetime):
        return now
    if isinstance(now, datetime.date):
        return datetime.datetime(now.year, now.month, now.day)
    return datetime.datetime.fromtimestamp(float(now))


def _to_date(today: datetime.date | datetime.datetime | float | int | str | None = None) -> datetime.date:
    if today is None:
        return datetime.date.today()
    if isinstance(today, datetime.datetime):
        return today.date()
    if isinstance(today, datetime.date):
        return today
    if isinstance(today, str):
        return datetime.date.fromisoformat(today.strip())
    return datetime.datetime.fromtimestamp(float(today)).date()


def date_str_for(now: datetime.datetime | datetime.date | float | int | None = None) -> str:
    """Returns YYYY-MM-DD for the given timestamp/date (local time)."""
    return _to_datetime(now).strftime("%Y-%m-%d")


def get_logs_dir(data_dir: str | None = None) -> str:
    return os.path.join(data_dir if data_dir is not None else _resolve_data_dir(), "logs")


def get_photos_dir(data_dir: str | None = None) -> str:
    return os.path.join(data_dir if data_dir is not None else _resolve_data_dir(), "photos")


def get_archive_dir(data_dir: str | None = None) -> str:
    return os.path.join(data_dir if data_dir is not None else _resolve_data_dir(), "archive")


def get_debug_log_path(
    now: datetime.datetime | datetime.date | float | int | None = None,
    data_dir: str | None = None,
) -> str:
    """Returns get_data_dir()/logs/debug-YYYY-MM-DD.log for the given date."""
    return os.path.join(get_logs_dir(data_dir), f"debug-{date_str_for(now)}.log")


def get_diary_log_path(
    now: datetime.datetime | datetime.date | float | int | None = None,
    data_dir: str | None = None,
) -> str:
    """Returns get_data_dir()/logs/YYYY-MM-DD.log for the given date."""
    return os.path.join(get_logs_dir(data_dir), f"{date_str_for(now)}.log")


class DailyDebugFileHandler(logging.Handler):
    """
    Logging handler that writes technical logs to get_data_dir()/logs/debug-YYYY-MM-DD.log
    and rolls over automatically at local midnight without touching legacy ik_agent.log.
    """

    def __init__(
        self,
        data_dir: str | None = None,
        encoding: str = "utf-8",
        now_fn: Callable[[], datetime.datetime] | None = None,
        on_rollover: Callable[[str, str], None] | None = None,
    ) -> None:
        super().__init__()
        self._data_dir = data_dir
        self._encoding = encoding
        self._now_fn = now_fn
        self._on_rollover = on_rollover
        self._current_date: str | None = None
        self._stream: Any = None
        self._io_lock = threading.RLock()

    def _current_dt(self) -> datetime.datetime:
        return self._now_fn() if self._now_fn is not None else datetime.datetime.now()

    def _ensure_stream(self, dt: datetime.datetime) -> tuple[Any, str | None, str]:
        today_str = dt.strftime("%Y-%m-%d")
        prev_date: str | None = None
        if self._stream is None or self._current_date != today_str:
            prev_date = self._current_date if self._current_date and self._current_date != today_str else None
            if self._stream is not None:
                try:
                    self._stream.flush()
                    self._stream.close()
                except Exception:
                    pass
                self._stream = None
            target = get_debug_log_path(now=dt, data_dir=self._data_dir)
            parent = os.path.dirname(target)
            if parent:
                os.makedirs(parent, exist_ok=True)
            self._stream = open(target, "a", encoding=self._encoding)
            self._current_date = today_str
        return self._stream, prev_date, today_str

    def emit(self, record: logging.LogRecord) -> None:
        prev_date: str | None = None
        new_date: str = ""
        try:
            msg = self.format(record)
            dt = self._current_dt()
            with self._io_lock:
                stream, prev_date, new_date = self._ensure_stream(dt)
                stream.write(msg + "\n")
                stream.flush()
        except Exception:
            self.handleError(record)
        if prev_date and self._on_rollover is not None:
            try:
                self._on_rollover(prev_date, new_date)
            except Exception:
                pass

    def close(self) -> None:
        with self._io_lock:
            if self._stream is not None:
                try:
                    self._stream.flush()
                    self._stream.close()
                except Exception:
                    pass
                self._stream = None
        super().close()


def _sanitize_diary_message(message: Any) -> str:
    text = str(message if message is not None else "")
    text = re.sub(r"[\r\n\t]+", " ", text)
    text = re.sub(r"\s{2,}", " ", text).strip()
    for pat, repl in _DIARY_SCRUB_PATTERNS:
        text = pat.sub(repl, text)
    if len(text) > 240:
        text = text[:237].rstrip() + "..."
    return text


def diary(
    message: str,
    *,
    now: datetime.datetime | datetime.date | float | int | None = None,
    data_dir: str | None = None,
) -> bool:
    """
    Appends a single plain-English timestamped line ('HH:MM <message>') to
    get_data_dir()/logs/YYYY-MM-DD.log. Scrubs secrets and NEVER raises errors.
    """
    try:
        clean = _sanitize_diary_message(message)
        if not clean:
            return False
        dt = _to_datetime(now)
        path = get_diary_log_path(now=dt, data_dir=data_dir)
        line = f"{dt.strftime('%H:%M')} {clean}\n"
        with _DIARY_LOCK:
            parent = os.path.dirname(path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(line)
        return True
    except Exception:
        return False


def reset_learned_dedupe() -> None:
    """Clears in-memory 60-second [LEARNED] deduplication state (for tests)."""
    with _LEARNED_DEDUPE_LOCK:
        _LEARNED_RECENT.clear()


def _timestamp_float(now: datetime.datetime | datetime.date | float | int | None = None) -> float:
    if now is None:
        return time.time()
    if isinstance(now, datetime.datetime):
        return now.timestamp()
    if isinstance(now, datetime.date):
        return datetime.datetime(now.year, now.month, now.day).timestamp()
    return float(now)


def log_learned(
    message: str,
    *,
    logger_obj: logging.Logger | None = None,
    now: datetime.datetime | datetime.date | float | int | None = None,
    data_dir: str | None = None,
    dedupe_seconds: float = 60.0,
) -> str | None:
    """
    Writes one plain-English '[LEARNED] ...' line to both `logger_obj` (shown in Live Logs)
    and today's daily diary, suppressing exact duplicates within `dedupe_seconds` (default 60s).
    Returns the emitted line, or None if suppressed/empty. Never raises.
    """
    try:
        clean = _sanitize_diary_message(message)
        if not clean:
            return None
        if clean.upper().startswith("[LEARNED]"):
            rest = clean[len("[LEARNED]"):].strip()
            line = f"[LEARNED] {rest}" if rest else "[LEARNED]"
        else:
            line = f"[LEARNED] {clean}"

        cur_ts = _timestamp_float(now)
        window = max(0.0, float(dedupe_seconds))
        with _LEARNED_DEDUPE_LOCK:
            prev_ts = _LEARNED_RECENT.get(line)
            if prev_ts is not None and 0.0 <= (cur_ts - prev_ts) < window:
                return None
            _LEARNED_RECENT[line] = cur_ts
            if len(_LEARNED_RECENT) > 256:
                cutoff = cur_ts - max(window, 60.0)
                stale = [k for k, v in _LEARNED_RECENT.items() if v < cutoff]
                for k in stale:
                    _LEARNED_RECENT.pop(k, None)

        if logger_obj is not None:
            try:
                logger_obj.info(line)
            except Exception:
                pass
        diary(line, now=now, data_dir=data_dir)
        return line
    except Exception:
        return None


def _count_learned_diary_lines(target_date: str, data_dir: str | None = None) -> int:
    """Counts '[LEARNED]' entries written to logs/YYYY-MM-DD.log for target_date."""
    try:
        path = os.path.join(get_logs_dir(data_dir), f"{target_date}.log")
        if not os.path.isfile(path):
            return 0
        count = 0
        with open(path, "r", encoding="utf-8", errors="ignore") as fh:
            for ln in fh:
                if "[LEARNED]" in ln:
                    count += 1
        return count
    except Exception:
        return 0


def _learned_names_for_date(brain: dict[str, Any] | None, target_date: str) -> list[str]:
    if not isinstance(brain, dict):
        return []
    events = brain.get("learned_events")
    if not isinstance(events, list):
        return []
    seen: set[str] = set()
    names: list[str] = []
    for ev in events:
        if not isinstance(ev, dict):
            continue
        name = str(ev.get("name") or "").strip()
        if not name:
            continue
        ts = ev.get("ts")
        if ts is not None:
            try:
                ev_day = date_str_for(float(ts))
                if ev_day != target_date:
                    continue
            except Exception:
                continue
        low = name.lower()
        if low not in seen:
            seen.add(low)
            names.append(name)
    return names


def build_diary_summary(
    *,
    date_str: str | None = None,
    reason: str = "Session summary",
    brain: dict[str, Any] | None = None,
    daily_metrics: dict[str, Any] | None = None,
    recoveries: int | None = None,
    data_dir: str | None = None,
    db_path: str | None = None,
) -> str:
    """
    Builds a concise plain-English daily summary block using existing brain stats
    and SQLite daily metrics counters. Never raises.
    """
    try:
        day_key = date_str or date_str_for()
        brain_data = brain
        if brain_data is None:
            try:
                from brain_lock import load_brain

                brain_data = load_brain()
            except Exception:
                brain_data = {}

        stats = brain_data.get("stats", {}) if isinstance(brain_data, dict) else {}
        if not isinstance(stats, dict):
            stats = {}

        upgrades = int(stats.get("upgrades_started", 0) or 0)
        troops = int(stats.get("troops_trained", 0) or 0)
        research = int(stats.get("research_started", 0) or 0)
        heals = int(stats.get("healing_cycles", 0) or 0)
        gathers = int(stats.get("resources_farmed", 0) or 0)
        gnomes = int(stats.get("gnomes_hunted", 0) or 0)

        idle_pct = 0.0
        blocked_pct = 0.0
        recov_count = int(recoveries) if recoveries is not None else 0

        metrics_row: dict[str, Any] | None = None
        if isinstance(daily_metrics, dict):
            if "builder_idle_pct" in daily_metrics or "blocked_rate" in daily_metrics:
                metrics_row = daily_metrics
            elif isinstance(daily_metrics.get("days"), list):
                for row in daily_metrics["days"]:
                    if isinstance(row, dict) and row.get("date") == day_key:
                        metrics_row = row
                        break
                if metrics_row is None and isinstance(daily_metrics.get("summary"), dict):
                    metrics_row = daily_metrics["summary"]
        else:
            try:
                import game_state as _gs

                resolved_db = db_path
                if resolved_db is None and data_dir is not None:
                    resolved_db = os.path.join(data_dir, "game_state.db")
                if resolved_db is None or os.path.exists(resolved_db):
                    rep = _gs.compute_daily_metrics(days=2, db_path=resolved_db)
                    for row in rep.get("days", []):
                        if isinstance(row, dict) and row.get("date") == day_key:
                            metrics_row = row
                            break
            except Exception:
                metrics_row = None

        if isinstance(metrics_row, dict):
            idle_pct = float(metrics_row.get("builder_idle_pct", 0.0) or 0.0)
            blocked_pct = float(metrics_row.get("blocked_rate", 0.0) or 0.0)
            if recoveries is None:
                recov_count = int(round(float(metrics_row.get("recoveries_per_day", 0) or 0)))
        elif recoveries is None and isinstance(brain_data, dict):
            tel = brain_data.get("telemetry", {})
            if isinstance(tel, dict):
                recov_count = int(tel.get("vision_recalls", 0) or 0) + int(tel.get("vision_failures", 0) or 0)

        learned_today = _learned_names_for_date(brain_data, day_key)
        learned_log_count = _count_learned_diary_lines(day_key, data_dir=data_dir)
        if learned_log_count > 0:
            if learned_today:
                learned_text = f"{learned_log_count} ({', '.join(learned_today[:12])})"
            else:
                learned_text = str(learned_log_count)
        elif learned_today:
            learned_text = ", ".join(learned_today[:12])
        else:
            learned_text = "none"
        clean_reason = _sanitize_diary_message(reason) or "Session summary"

        return (
            f"--- Daily Summary ({day_key} | {clean_reason}) ---\n"
            f"Upgrades: {upgrades} | Troops: {troops} | Research: {research} | "
            f"Heals: {heals} | Gathers: {gathers} | Gnome hunts: {gnomes}\n"
            f"Idle builder: {idle_pct:.1f}% | Blocked: {blocked_pct:.1f}% | Recoveries: {recov_count}\n"
            f"Learned today: {learned_text}\n"
            f"---\n"
        )
    except Exception:
        return ""


def append_diary_summary(
    *,
    date_str: str | None = None,
    reason: str = "Session summary",
    brain: dict[str, Any] | None = None,
    daily_metrics: dict[str, Any] | None = None,
    recoveries: int | None = None,
    data_dir: str | None = None,
    db_path: str | None = None,
) -> bool:
    """Appends a plain-English daily summary block to logs/YYYY-MM-DD.log. Never raises."""
    try:
        day_key = date_str or date_str_for()
        block = build_diary_summary(
            date_str=day_key,
            reason=reason,
            brain=brain,
            daily_metrics=daily_metrics,
            recoveries=recoveries,
            data_dir=data_dir,
            db_path=db_path,
        )
        if not block:
            return False
        path = os.path.join(get_logs_dir(data_dir), f"{day_key}.log")
        with _DIARY_LOCK:
            parent = os.path.dirname(path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(block)
        return True
    except Exception:
        return False


def _parse_iso_date(date_str: str) -> datetime.date | None:
    try:
        return datetime.date.fromisoformat(date_str)
    except ValueError:
        return None


def _allocate_unique_zip_path(archive_dir: str, date_str: str) -> str:
    """Returns archive/YYYY-MM-DD.zip or YYYY-MM-DD-N.zip; never overwrites an existing zip."""
    candidate = os.path.join(archive_dir, f"{date_str}.zip")
    if not os.path.exists(candidate):
        return candidate
    suffix = 2
    while True:
        candidate = os.path.join(archive_dir, f"{date_str}-{suffix}.zip")
        if not os.path.exists(candidate):
            return candidate
        suffix += 1


def _collect_archivable_days(
    base_dir: str,
    ref_date: datetime.date,
    days_old: int,
) -> dict[str, dict[str, Any]]:
    """
    Scans logs/ and photos/ for dates strictly older than `days_old` days based on the
    YYYY-MM-DD date in the filename/folder name (never file mtime).
    Today (age 0) and the last `days_old` days (age 1..days_old) are never touched.
    """
    logs_dir = os.path.join(base_dir, "logs")
    photos_dir = os.path.join(base_dir, "photos")
    buckets: dict[str, dict[str, Any]] = {}

    def _ensure_bucket(d_str: str) -> dict[str, Any] | None:
        parsed = _parse_iso_date(d_str)
        if parsed is None:
            return None
        age_days = (ref_date - parsed).days
        if age_days <= days_old:
            return None
        if d_str not in buckets:
            buckets[d_str] = {"files": [], "photo_dirs": []}
        return buckets[d_str]

    if os.path.isdir(logs_dir):
        for fname in sorted(os.listdir(logs_dir)):
            fpath = os.path.join(logs_dir, fname)
            if not os.path.isfile(fpath):
                continue
            m = _DATE_DIARY_RE.match(fname) or _DATE_DEBUG_RE.match(fname)
            if not m:
                continue
            bucket = _ensure_bucket(m.group(1))
            if bucket is not None:
                arcname = f"logs/{fname}"
                bucket["files"].append((fpath, arcname))

    if os.path.isdir(photos_dir):
        for dname in sorted(os.listdir(photos_dir)):
            dpath = os.path.join(photos_dir, dname)
            if not os.path.isdir(dpath):
                continue
            m = _DATE_DIR_RE.match(dname)
            if not m:
                continue
            bucket = _ensure_bucket(m.group(1))
            if bucket is None:
                continue
            day_files: list[tuple[str, str]] = []
            for walk_root, _, filenames in os.walk(dpath):
                for fn in sorted(filenames):
                    fp = os.path.join(walk_root, fn)
                    if os.path.isfile(fp):
                        rel = os.path.relpath(fp, base_dir).replace("\\", "/")
                        day_files.append((fp, rel))
            if day_files:
                bucket["files"].extend(day_files)
                bucket["photo_dirs"].append(dpath)

    return {d: b for d, b in sorted(buckets.items()) if b["files"]}


def _remove_empty_dirs_bottom_up(root_dir: str) -> None:
    """Removes empty subdirectories and root_dir only if completely empty."""
    if not os.path.isdir(root_dir):
        return
    for walk_root, _, _ in os.walk(root_dir, topdown=False):
        try:
            if not os.listdir(walk_root):
                os.rmdir(walk_root)
        except OSError:
            pass


def archive_old_days(
    days_old: int = 7,
    *,
    data_dir: str | None = None,
    today: datetime.date | datetime.datetime | float | int | str | None = None,
) -> dict[str, Any]:
    """
    Zips logs/YYYY-MM-DD.log, logs/debug-YYYY-MM-DD.log, and photos/YYYY-MM-DD/
    for every date older than `days_old` days (by filename/folder date, not mtime)
    into archive/YYYY-MM-DD.zip (or -2, -3 if an archive already exists).

    Writes to a .partial file, verifies CRC with zipfile.testzip() and file count,
    renames to the final zip, and only then deletes the archived originals.
    Never overwrites or deletes existing zips, never touches today or the last `days_old` days,
    and never raises.
    """
    report: dict[str, Any] = {"archived": [], "failed": [], "skipped": []}
    try:
        base_dir = data_dir if data_dir is not None else _resolve_data_dir()
        ref_date = _to_date(today)
        cutoff_days = max(0, int(days_old))

        with _ARCHIVE_LOCK:
            candidates = _collect_archivable_days(base_dir, ref_date, cutoff_days)
            if not candidates:
                return report

            archive_dir = get_archive_dir(base_dir)
            os.makedirs(archive_dir, exist_ok=True)

            for date_str, info in candidates.items():
                files: list[tuple[str, str]] = info["files"]
                photo_dirs: list[str] = info["photo_dirs"]
                partial_path: str | None = None
                try:
                    final_zip = _allocate_unique_zip_path(archive_dir, date_str)
                    partial_path = f"{final_zip}.{os.getpid()}.{threading.get_ident()}.partial"

                    with zipfile.ZipFile(partial_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                        for abs_path, arcname in files:
                            zf.write(abs_path, arcname=arcname)

                    # Verify integrity (CRC + exact file count) before rename
                    with zipfile.ZipFile(partial_path, "r") as zf:
                        bad_member = zf.testzip()
                        if bad_member is not None:
                            raise RuntimeError(f"Zip integrity check failed on member '{bad_member}'")
                        zip_count = len(zf.namelist())
                        if zip_count != len(files):
                            raise RuntimeError(
                                f"Zip file count mismatch (expected {len(files)}, got {zip_count})"
                            )

                    # Re-check uniqueness right before rename so an existing zip is never overwritten
                    final_zip = _allocate_unique_zip_path(archive_dir, date_str)
                    os.rename(partial_path, final_zip)
                    partial_path = None

                    # Only delete originals AFTER verified zip is safely renamed
                    for abs_path, _ in files:
                        try:
                            if os.path.isfile(abs_path):
                                os.remove(abs_path)
                        except OSError as exc:
                            _logger.debug(f"[ARCHIVE] Could not remove archived file {abs_path}: {exc}")
                    for pdir in photo_dirs:
                        _remove_empty_dirs_bottom_up(pdir)

                    report["archived"].append(
                        {"date": date_str, "zip_path": final_zip, "file_count": len(files)}
                    )
                except Exception as exc:
                    _logger.debug(f"[ARCHIVE] Failed archiving {date_str}: {exc}")
                    if partial_path and os.path.exists(partial_path):
                        try:
                            os.remove(partial_path)
                        except OSError:
                            pass
                    report["failed"].append({"date": date_str, "error": str(exc)})
    except Exception as exc:
        _logger.debug(f"[ARCHIVE] archive_old_days aborted: {exc}")
        report["failed"].append({"date": "*", "error": str(exc)})
    return report
