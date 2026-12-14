import difflib
import json
import logging
import math
import os
import re
import socket
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from brain_lock import DECISION_TYPES, get_data_dir, snapshot_brain_version
from game_state import (
    _db_connection,
    action_to_decision_type,
    get_decision_type_stats,
)

_DEFAULT_DATA_DIR = get_data_dir()
DATA_DIR = _DEFAULT_DATA_DIR

OLLAMA_CHAT_URL = "http://127.0.0.1:11434/api/chat"
OLLAMA_EMBEDDINGS_URL = "http://127.0.0.1:11434/api/embeddings"

MAX_PLAYBOOK_RULES = 60
CONFIDENCE_DECAY_PER_DAY = 0.98
MIN_RULE_CONFIDENCE = 0.25
REFLECT_IDLE_THRESHOLD_SECONDS = 600.0
REFLECT_INTERVAL_SECONDS = 86400.0
REFLECT_MAX_RULES = 5
SKILL_MIN_LEN = 2
SKILL_MAX_LEN = 6
SKILL_CONSECUTIVE_RUNS = 5

_VALID_PLAYBOOK_TYPES = (*DECISION_TYPES, "general")
_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "when", "into",
    "your", "are", "was", "were", "have", "has", "not", "but", "all",
    "can", "will", "use", "only", "before", "after",
}

REFLECT_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "rules": {
            "type": "array",
            "maxItems": REFLECT_MAX_RULES,
            "items": {
                "type": "object",
                "properties": {
                    "decision_type": {"type": "string"},
                    "rule_text": {"type": "string", "maxLength": 220},
                    "evidence": {"type": "integer", "minimum": 1},
                },
                "required": ["decision_type", "rule_text", "evidence"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["rules"],
    "additionalProperties": False,
}

_logger = logging.getLogger("IKMemory")


def _ensure_memory_tables(conn: Any) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS playbook (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            rule_text TEXT NOT NULL,
            decision_type TEXT NOT NULL DEFAULT 'general',
            evidence_count INTEGER NOT NULL DEFAULT 1,
            confidence REAL NOT NULL DEFAULT 0.7,
            pinned INTEGER NOT NULL DEFAULT 0,
            embedding TEXT NOT NULL DEFAULT '[]',
            created_at REAL NOT NULL,
            last_used_at REAL NOT NULL,
            last_decayed_at REAL NOT NULL DEFAULT 0.0
        );
        CREATE INDEX IF NOT EXISTS idx_playbook_conf ON playbook(pinned, confidence, evidence_count);

        CREATE TABLE IF NOT EXISTS memory_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS skills (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            skill_id TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            steps TEXT NOT NULL,
            decision_type TEXT NOT NULL DEFAULT 'general',
            success_count INTEGER NOT NULL DEFAULT 5,
            total_count INTEGER NOT NULL DEFAULT 5,
            success_rate REAL NOT NULL DEFAULT 1.0,
            created_at REAL NOT NULL,
            last_used_at REAL NOT NULL
        );
        """
    )


def init_memory_db(db_path: str | None = None) -> None:
    with _db_connection(db_path) as conn:
        _ensure_memory_tables(conn)


def _sanitize_model_name(raw: str | None, default: str) -> str:
    cleaned = str(raw or "").strip()
    if cleaned and re.fullmatch(r"[A-Za-z0-9._:/-]{1,64}", cleaned) and not cleaned.startswith("-"):
        return cleaned
    return default


def read_memory_config(config_path: str | None = None) -> dict[str, str]:
    cfg_dir = DATA_DIR if DATA_DIR != _DEFAULT_DATA_DIR else get_data_dir()
    cfg = config_path or os.path.join(cfg_dir, "launcher_config.json")
    defaults = {"chat_model": "moondream", "embedding_model": "nomic-embed-text"}
    if not os.path.exists(cfg):
        return defaults
    try:
        raw = json.loads(Path(cfg).read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return defaults
        return {
            "chat_model": _sanitize_model_name(raw.get("planner_model") or raw.get("vision_model"), "moondream"),
            "embedding_model": _sanitize_model_name(raw.get("embedding_model"), "nomic-embed-text"),
        }
    except Exception:
        return defaults


def normalize_decision_type(raw_type: str | None) -> str:
    t = str(raw_type or "general").strip().lower()
    aliases = {
        "builder": "builders",
        "buildings": "builders",
        "building": "builders",
        "troop": "troops",
        "military": "troops",
        "heal": "troops",
        "train": "troops",
        "academy": "research",
        "tech": "research",
        "march": "world",
        "gather": "world",
        "gnome": "world",
    }
    mapped = aliases.get(t, t)
    return mapped if mapped in _VALID_PLAYBOOK_TYPES else "general"


def _normalize_rule_for_match(text: str) -> str:
    return re.sub(r"[^a-z0-9\s]+", " ", str(text or "").lower()).strip()


def _rules_are_duplicate(text_a: str, text_b: str) -> bool:
    na = _normalize_rule_for_match(text_a)
    nb = _normalize_rule_for_match(text_b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    if difflib.SequenceMatcher(None, na, nb).ratio() >= 0.88:
        return True
    ta = set(na.split()) - _STOPWORDS
    tb = set(nb.split()) - _STOPWORDS
    if ta and tb:
        jacc = len(ta & tb) / float(len(ta | tb))
        if jacc >= 0.78:
            return True
    return False


def _is_valid_rule_text(rule_text: str) -> bool:
    txt = str(rule_text or "").strip()
    if len(txt) < 8 or len(txt) > 220:
        return False
    if re.search(r"(ghp_[A-Za-z0-9]{12,}|\bscaled_[xy]\b|tap_point|\(\s*\d{3,4}\s*,\s*\d{3,4}\s*\))", txt, re.IGNORECASE):
        return False
    return True


def _row_to_rule_dict(row: Any) -> dict[str, Any]:
    try:
        emb = json.loads(row["embedding"] or "[]")
        if not isinstance(emb, list):
            emb = []
    except Exception:
        emb = []
    return {
        "id": int(row["id"]),
        "rule_text": str(row["rule_text"]),
        "decision_type": str(row["decision_type"]),
        "evidence_count": int(row["evidence_count"]),
        "confidence": float(row["confidence"]),
        "pinned": bool(row["pinned"]),
        "embedding": emb,
        "created_at": float(row["created_at"]),
        "last_used_at": float(row["last_used_at"]),
    }


def list_playbook_rules(db_path: str | None = None) -> list[dict[str, Any]]:
    """Lists all playbook rules ordered with pinned first, then confidence & evidence."""
    with _db_connection(db_path) as conn:
        _ensure_memory_tables(conn)
        rows = conn.execute(
            """
            SELECT id, rule_text, decision_type, evidence_count, confidence, pinned, embedding, created_at, last_used_at
            FROM playbook
            ORDER BY pinned DESC, confidence DESC, evidence_count DESC, id ASC
            """
        ).fetchall()
        return [_row_to_rule_dict(r) for r in rows]


def _prune_playbook_conn(
    conn: Any,
    max_rules: int = MAX_PLAYBOOK_RULES,
    min_confidence: float = MIN_RULE_CONFIDENCE,
) -> int:
    """Prunes weak rules and excess rules beyond max_rules; pinned rules are NEVER pruned."""
    deleted = 0
    cur_weak = conn.execute(
        "DELETE FROM playbook WHERE pinned = 0 AND confidence < ?",
        (float(min_confidence),),
    )
    deleted += int(cur_weak.rowcount or 0)

    total_row = conn.execute("SELECT COUNT(*) FROM playbook").fetchone()
    total = int(total_row[0] or 0)
    if total > int(max_rules):
        excess = total - int(max_rules)
        victims = conn.execute(
            """
            SELECT id FROM playbook
            WHERE pinned = 0
            ORDER BY (confidence * (1.0 + 0.1 * evidence_count)) ASC, last_used_at ASC, id ASC
            LIMIT ?
            """,
            (excess,),
        ).fetchall()
        victim_ids = [int(v[0]) for v in victims]
        if victim_ids:
            placeholders = ",".join("?" for _ in victim_ids)
            cur_ex = conn.execute(f"DELETE FROM playbook WHERE id IN ({placeholders}) AND pinned = 0", victim_ids)
            deleted += int(cur_ex.rowcount or 0)
    return deleted


def prune_playbook_rules(
    max_rules: int = MAX_PLAYBOOK_RULES,
    min_confidence: float = MIN_RULE_CONFIDENCE,
    db_path: str | None = None,
) -> int:
    with _db_connection(db_path) as conn:
        _ensure_memory_tables(conn)
        return _prune_playbook_conn(conn, max_rules=max_rules, min_confidence=min_confidence)
def apply_confidence_decay(
    now: float | None = None,
    decay_rate_per_day: float = CONFIDENCE_DECAY_PER_DAY,
    min_confidence: float = MIN_RULE_CONFIDENCE,
    prune: bool = True,
    db_path: str | None = None,
) -> dict[str, int]:
    """Applies exponential x0.98/day confidence decay to unpinned rules and optionally prunes weak ones."""
    cur_now = float(now if now is not None else time.time())
    updated = 0
    pruned = 0
    with _db_connection(db_path) as conn:
        _ensure_memory_tables(conn)
        rows = conn.execute(
            "SELECT id, confidence, pinned, created_at, last_decayed_at FROM playbook"
        ).fetchall()
        for r in rows:
            if int(r["pinned"]):
                continue
            ref_ts = float(r["last_decayed_at"] or 0.0) or float(r["created_at"])
            elapsed_days = max(0.0, (cur_now - ref_ts) / 86400.0)
            if elapsed_days <= 0.0:
                continue
            new_conf = round(
                max(0.0, min(1.0, float(r["confidence"]) * (float(decay_rate_per_day) ** elapsed_days))),
                6,
            )
            conn.execute(
                "UPDATE playbook SET confidence = ?, last_decayed_at = ? WHERE id = ?",
                (new_conf, cur_now, int(r["id"])),
            )
            updated += 1
        if prune:
            pruned = _prune_playbook_conn(conn, max_rules=MAX_PLAYBOOK_RULES, min_confidence=min_confidence)
    return {"decayed": updated, "pruned": pruned}


def add_or_merge_playbook_rule(
    rule_text: str,
    decision_type: str = "general",
    evidence_count: int = 1,
    confidence: float = 0.7,
    pinned: bool = False,
    embedding: list[float] | None = None,
    now: float | None = None,
    db_path: str | None = None,
) -> dict[str, Any] | None:
    """Inserts a validated rule or merges duplicate text by incrementing evidence_count."""
    clean_text = re.sub(r"\s+", " ", str(rule_text or "").strip())[:220]
    if not _is_valid_rule_text(clean_text):
        return None
    dtype = normalize_decision_type(decision_type)
    evid = max(1, int(evidence_count))
    conf = round(max(0.0, min(1.0, float(confidence))), 4)
    cur_now = float(now if now is not None else time.time())
    emb_json = json.dumps(list(embedding) if embedding else [])

    with _db_connection(db_path) as conn:
        _ensure_memory_tables(conn)
        existing = conn.execute(
            "SELECT id, rule_text, decision_type, evidence_count, confidence, pinned FROM playbook"
        ).fetchall()
        for row in existing:
            if str(row["decision_type"]) == dtype or dtype == "general" or str(row["decision_type"]) == "general":
                if _rules_are_duplicate(clean_text, str(row["rule_text"])):
                    new_evid = int(row["evidence_count"]) + evid
                    new_conf = round(min(1.0, max(float(row["confidence"]), conf) + 0.05), 4)
                    new_pin = 1 if (int(row["pinned"]) or pinned) else 0
                    conn.execute(
                        """
                        UPDATE playbook
                        SET evidence_count = ?, confidence = ?, pinned = ?, last_used_at = ?, last_decayed_at = ?
                        WHERE id = ?
                        """,
                        (new_evid, new_conf, new_pin, cur_now, cur_now, int(row["id"])),
                    )
                    return {
                        "id": int(row["id"]),
                        "merged": True,
                        "evidence_count": new_evid,
                        "confidence": new_conf,
                        "decision_type": str(row["decision_type"]),
                        "rule_text": str(row["rule_text"]),
                    }

        cur = conn.execute(
            """
            INSERT INTO playbook (
                rule_text, decision_type, evidence_count, confidence, pinned, embedding, created_at, last_used_at, last_decayed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (clean_text, dtype, evid, conf, 1 if pinned else 0, emb_json, cur_now, cur_now, cur_now),
        )
        new_id = int(cur.lastrowid)
        _prune_playbook_conn(conn, max_rules=MAX_PLAYBOOK_RULES, min_confidence=MIN_RULE_CONFIDENCE)
        still_present = conn.execute("SELECT id FROM playbook WHERE id = ?", (new_id,)).fetchone()
        return {
            "id": new_id,
            "merged": False,
            "kept": still_present is not None,
            "evidence_count": evid,
            "confidence": conf,
            "decision_type": dtype,
            "rule_text": clean_text,
        }


def pin_playbook_rule(rule_id: int, pinned: bool = True, db_path: str | None = None) -> bool:
    with _db_connection(db_path) as conn:
        _ensure_memory_tables(conn)
        cur = conn.execute(
            "UPDATE playbook SET pinned = ? WHERE id = ?",
            (1 if pinned else 0, int(rule_id)),
        )
        return int(cur.rowcount or 0) > 0


def edit_playbook_rule(
    rule_id: int,
    rule_text: str | None = None,
    decision_type: str | None = None,
    confidence: float | None = None,
    db_path: str | None = None,
) -> bool:
    with _db_connection(db_path) as conn:
        _ensure_memory_tables(conn)
        row = conn.execute(
            "SELECT rule_text, decision_type, confidence FROM playbook WHERE id = ?",
            (int(rule_id),),
        ).fetchone()
        if row is None:
            return False
        new_text = str(row["rule_text"])
        if rule_text is not None:
            cleaned = re.sub(r"\s+", " ", str(rule_text).strip())[:220]
            if not _is_valid_rule_text(cleaned):
                return False
            new_text = cleaned
        new_type = normalize_decision_type(decision_type) if decision_type is not None else str(row["decision_type"])
        new_conf = (
            round(max(0.0, min(1.0, float(confidence))), 4)
            if confidence is not None
            else float(row["confidence"])
        )
        emb_sql = ", embedding = '[]'" if new_text != str(row["rule_text"]) else ""
        conn.execute(
            f"UPDATE playbook SET rule_text = ?, decision_type = ?, confidence = ?{emb_sql} WHERE id = ?",
            (new_text, new_type, new_conf, int(rule_id)),
        )
        return True


def delete_playbook_rule(rule_id: int, db_path: str | None = None) -> bool:
    with _db_connection(db_path) as conn:
        _ensure_memory_tables(conn)
        cur = conn.execute("DELETE FROM playbook WHERE id = ?", (int(rule_id),))
        return int(cur.rowcount or 0) > 0


def get_ollama_embedding(
    text: str,
    model: str | None = None,
    timeout: float = 5.0,
    url: str = OLLAMA_EMBEDDINGS_URL,
    config_path: str | None = None,
) -> list[float] | None:
    """Embeds text via Ollama POST /api/embeddings (nomic-embed-text by default)."""
    if not str(text or "").strip():
        return None
    cfg = read_memory_config(config_path)
    chosen = _sanitize_model_name(model or cfg.get("embedding_model"), "nomic-embed-text")
    payload = json.dumps({"model": chosen, "prompt": str(text)[:1500]}).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=float(timeout)) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="ignore"))
        emb = body.get("embedding") if isinstance(body, dict) else None
        if isinstance(emb, list) and len(emb) > 0 and all(isinstance(x, (int, float)) for x in emb):
            return [float(x) for x in emb]
    except Exception:
        return None
    return None


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(float(a) * float(b) for a, b in zip(vec_a, vec_b))
    na = math.sqrt(sum(float(a) * float(a) for a in vec_a))
    nb = math.sqrt(sum(float(b) * float(b) for b in vec_b))
    if na <= 0.0 or nb <= 0.0:
        return 0.0
    return dot / (na * nb)


def keyword_overlap_score(query_text: str, rule_text: str) -> float:
    qa = set(_normalize_rule_for_match(query_text).split()) - _STOPWORDS
    qb = set(_normalize_rule_for_match(rule_text).split()) - _STOPWORDS
    if not qa or not qb:
        return 0.0
    inter = len(qa & qb)
    union = len(qa | qb)
    return inter / float(union) if union else 0.0


def retrieve_top_playbook_rules(
    query_text: str,
    top_k: int = 5,
    decision_types: set[str] | list[str] | None = None,
    db_path: str | None = None,
    embed_model: str | None = None,
    embed_url: str = OLLAMA_EMBEDDINGS_URL,
    config_path: str | None = None,
    update_last_used: bool = True,
) -> tuple[list[dict[str, Any]], str]:
    """
    Retrieves top K rules by cosine similarity via Ollama /api/embeddings,
    falling back seamlessly to keyword overlap if embeddings fail.
    """
    rules = list_playbook_rules(db_path=db_path)
    if decision_types:
        allowed = {normalize_decision_type(d) for d in decision_types} | {"general"}
        filtered = [r for r in rules if r["decision_type"] in allowed]
        if filtered:
            rules = filtered
    if not rules:
        return [], "empty"

    q_vec = get_ollama_embedding(query_text, model=embed_model, url=embed_url, config_path=config_path)
    scored: list[tuple[tuple[float, float, int], dict[str, Any]]] = []
    mode = "keyword_fallback"

    if q_vec is not None:
        all_embedded = True
        updated_embs: dict[int, list[float]] = {}
        for r in rules:
            r_vec = r.get("embedding") or []
            if not (isinstance(r_vec, list) and len(r_vec) == len(q_vec)):
                r_vec = get_ollama_embedding(r["rule_text"], model=embed_model, url=embed_url, config_path=config_path)
                if r_vec is None or len(r_vec) != len(q_vec):
                    all_embedded = False
                    break
                r["embedding"] = r_vec
                updated_embs[r["id"]] = r_vec
        if all_embedded:
            mode = "embeddings"
            if updated_embs:
                with _db_connection(db_path) as conn:
                    _ensure_memory_tables(conn)
                    for rid, vec in updated_embs.items():
                        conn.execute("UPDATE playbook SET embedding = ? WHERE id = ?", (json.dumps(vec), rid))
            for r in rules:
                sim = cosine_similarity(q_vec, r["embedding"])
                scored.append(((sim, float(r["confidence"]), int(r["evidence_count"])), r))

    if mode != "embeddings":
        for r in rules:
            ov = keyword_overlap_score(query_text, r["rule_text"])
            scored.append(((ov, float(r["confidence"]), int(r["evidence_count"])), r))

    scored.sort(key=lambda item: item[0], reverse=True)
    top_rules = [item[1] for item in scored[: max(1, int(top_k))]]

    if update_last_used and top_rules:
        cur_now = time.time()
        with _db_connection(db_path) as conn:
            _ensure_memory_tables(conn)
            for r in top_rules:
                conn.execute("UPDATE playbook SET last_used_at = ? WHERE id = ?", (cur_now, r["id"]))
                r["last_used_at"] = cur_now

    return top_rules, mode


def retrieve_top_rule_texts(
    query_text: str,
    top_k: int = 5,
    db_path: str | None = None,
    embed_model: str | None = None,
    embed_url: str = OLLAMA_EMBEDDINGS_URL,
    config_path: str | None = None,
) -> list[str]:
    rules, _ = retrieve_top_playbook_rules(
        query_text,
        top_k=top_k,
        db_path=db_path,
        embed_model=embed_model,
        embed_url=embed_url,
        config_path=config_path,
    )
    return [f"[{r['decision_type']}] {r['rule_text']}" for r in rules]
def build_daily_reflection_summary(
    since_ts: float,
    now: float | None = None,
    db_path: str | None = None,
) -> dict[str, Any]:
    """Aggregates last 24h states/actions/outcomes counts (never raw screenshots) for reflection."""
    cur_now = float(now if now is not None else time.time())
    with _db_connection(db_path) as conn:
        _ensure_memory_tables(conn)
        st_rows = conn.execute(
            "SELECT screen_type, resources_near_cap, open_prerequisites FROM states WHERE timestamp >= ?",
            (since_ts,),
        ).fetchall()
        act_rows = conn.execute(
            """
            SELECT a.action, a.target, a.source, a.decision_type, o.verified, o.notes
            FROM actions a
            LEFT JOIN outcomes o ON o.action_id = a.id
            WHERE a.timestamp >= ?
            """,
            (since_ts,),
        ).fetchall()

    screen_counts: dict[str, int] = {}
    cap_counts: dict[str, int] = {}
    for s in st_rows:
        st = str(s["screen_type"] or "unknown")
        screen_counts[st] = screen_counts.get(st, 0) + 1
        try:
            caps = json.loads(s["resources_near_cap"] or "[]")
            for c in caps:
                cap_counts[str(c)] = cap_counts.get(str(c), 0) + 1
        except Exception:
            pass

    action_stats: dict[str, dict[str, int]] = {}
    failure_notes: dict[str, int] = {}
    for r in act_rows:
        key = f"{r['source']}:{r['action']}"
        entry = action_stats.setdefault(key, {"total": 0, "verified": 0, "failed": 0})
        entry["total"] += 1
        if r["verified"] is not None:
            if int(r["verified"]) == 1:
                entry["verified"] += 1
            else:
                entry["failed"] += 1
                note = str(r["notes"] or "").strip()[:60]
                if note:
                    failure_notes[note] = failure_notes.get(note, 0) + 1

    return {
        "window_hours": round((cur_now - since_ts) / 3600.0, 2),
        "states_total": len(st_rows),
        "screen_counts": screen_counts,
        "resources_near_cap_counts": cap_counts,
        "action_outcome_counts": action_stats,
        "top_failure_notes": sorted(failure_notes.items(), key=lambda x: -x[1])[:5],
        "shadow_agreement": get_decision_type_stats(db_path=db_path),
    }


def _strip_fences(txt: str) -> str:
    cleaned = str(txt or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def reflect_daily(
    bot_idle_seconds: float | None = None,
    last_active_ts: float | None = None,
    now: float | None = None,
    url: str = OLLAMA_CHAT_URL,
    model: str | None = None,
    timeout: float = 90.0,
    config_path: str | None = None,
    db_path: str | None = None,
    embed_url: str = OLLAMA_EMBEDDINGS_URL,
    versions_dir: str | None = None,
) -> dict[str, Any]:
    """
    Runs daily reflection when the bot has been idle >=10m and no reflection ran in 24h.
    Sends aggregated 24h counts (no screenshots) to Ollama, validates <=5 rules, and merges them.
    """
    cur_now = float(now if now is not None else time.time())
    if bot_idle_seconds is not None:
        idle_s = float(bot_idle_seconds)
    elif last_active_ts is not None:
        idle_s = max(0.0, cur_now - float(last_active_ts))
    else:
        idle_s = 0.0

    if idle_s < REFLECT_IDLE_THRESHOLD_SECONDS:
        return {"ran": False, "reason": "not_idle_10m", "added": 0, "merged": 0, "rules": []}

    with _db_connection(db_path) as conn:
        _ensure_memory_tables(conn)
        meta_row = conn.execute("SELECT value FROM memory_meta WHERE key = 'last_reflection_at'").fetchone()
        last_refl = float(meta_row["value"]) if meta_row else 0.0

    if last_refl > 0.0 and (cur_now - last_refl) < REFLECT_INTERVAL_SECONDS:
        return {"ran": False, "reason": "ran_within_24h", "added": 0, "merged": 0, "rules": []}

    snapshot_name: str | None = None
    try:
        snapshot_name = snapshot_brain_version(label="nightly", now=cur_now, versions_dir=versions_dir)
    except Exception as exc:
        _logger.debug(f"[BRAIN VERSION] Pre-reflection snapshot skipped: {exc}")

    apply_confidence_decay(now=cur_now, db_path=db_path)
    summary = build_daily_reflection_summary(since_ts=cur_now - REFLECT_INTERVAL_SECONDS, now=cur_now, db_path=db_path)
    cfg = read_memory_config(config_path)
    chosen_model = _sanitize_model_name(model or cfg.get("chat_model"), "moondream")

    prompt = (
        "Reflect on the last 24h aggregated telemetry counts for Infinity Kingdom (no images). "
        "Derive up to 5 concise reusable strategy rules strictly as JSON matching "
        '{"rules": [{"decision_type": "builders|troops|research|world|general", "rule_text": "...", "evidence": 1}]}. '
        "Never include screen coordinates or secrets.\n"
        f"Summary: {json.dumps(summary)}"
    )
    payload = {
        "model": chosen_model,
        "messages": [
            {"role": "system", "content": "Extract concise verified strategy rules from aggregated counts as JSON."},
            {"role": "user", "content": prompt},
        ],
        "stream": False,
        "format": REFLECT_JSON_SCHEMA,
        "options": {"temperature": 0.2},
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=float(timeout)) as resp:
            envelope = json.loads(resp.read().decode("utf-8", errors="ignore"))
        content = (envelope.get("message") or {}).get("content") if isinstance(envelope, dict) else None
        if content is None and isinstance(envelope, dict):
            content = envelope.get("response", envelope)
        parsed = content if isinstance(content, dict) else json.loads(_strip_fences(str(content or "")))
        raw_rules = parsed.get("rules", []) if isinstance(parsed, dict) else []
        if not isinstance(raw_rules, list):
            raise ValueError("reflection rules must be a list")
    except (TimeoutError, socket.timeout, urllib.error.URLError, json.JSONDecodeError, ValueError, TypeError) as exc:
        _logger.warning(f"[REFLECT] Skipped reflection ({exc})")
        return {"ran": False, "reason": f"ollama_error:{exc}", "added": 0, "merged": 0, "rules": []}

    added = 0
    merged = 0
    stored_rules: list[dict[str, Any]] = []
    for item in raw_rules[:REFLECT_MAX_RULES]:
        if not isinstance(item, dict):
            continue
        r_text = str(item.get("rule_text") or "").strip()
        if not _is_valid_rule_text(r_text):
            continue
        d_type = normalize_decision_type(item.get("decision_type"))
        try:
            evid = max(1, int(item.get("evidence") or 1))
        except (TypeError, ValueError):
            evid = 1
        emb = get_ollama_embedding(r_text, model=cfg.get("embedding_model"), url=embed_url, config_path=config_path)
        res = add_or_merge_playbook_rule(
            r_text,
            decision_type=d_type,
            evidence_count=evid,
            confidence=min(0.9, 0.55 + 0.05 * min(6, evid)),
            embedding=emb,
            now=cur_now,
            db_path=db_path,
        )
        if res:
            stored_rules.append(res)
            if res.get("merged"):
                merged += 1
            else:
                added += 1

    with _db_connection(db_path) as conn:
        _ensure_memory_tables(conn)
        for m_key in ("last_reflection_at", "last_learning_update_at"):
            conn.execute(
                "INSERT INTO memory_meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (m_key, str(cur_now)),
            )

    _logger.info(f"[REFLECT] Completed daily reflection: added={added}, merged={merged}")
    return {"ran": True, "reason": "ok", "added": added, "merged": merged, "rules": stored_rules, "snapshot": snapshot_name}


def _skill_slug(steps: list[str]) -> str:
    joined = "__".join(re.sub(r"[^a-zA-Z0-9]+", "_", s).strip("_").lower() for s in steps)
    return f"skill:{joined[:72]}"


def _infer_skill_decision_type(steps: list[str]) -> str:
    dtypes = {action_to_decision_type(s) for s in steps}
    dtypes.discard("")
    return next(iter(dtypes)) if len(dtypes) == 1 else "general"


def upsert_skill(
    name: str,
    steps: list[str],
    success_rate: float = 1.0,
    success_count: int = SKILL_CONSECUTIVE_RUNS,
    total_count: int = SKILL_CONSECUTIVE_RUNS,
    now: float | None = None,
    db_path: str | None = None,
) -> dict[str, Any] | None:
    clean_steps = [str(s).strip() for s in (steps or []) if str(s).strip()]
    if not (SKILL_MIN_LEN <= len(clean_steps) <= SKILL_MAX_LEN):
        return None
    cur_now = float(now if now is not None else time.time())
    sid = _skill_slug(clean_steps)
    dtype = _infer_skill_decision_type(clean_steps)
    rate = round(max(0.0, min(1.0, float(success_rate))), 4)
    clean_name = str(name or f"Routine: {' -> '.join(clean_steps)}").strip()[:96]

    with _db_connection(db_path) as conn:
        _ensure_memory_tables(conn)
        conn.execute(
            """
            INSERT INTO skills (skill_id, name, steps, decision_type, success_count, total_count, success_rate, created_at, last_used_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(skill_id) DO UPDATE SET
                name = excluded.name,
                steps = excluded.steps,
                decision_type = excluded.decision_type,
                success_count = excluded.success_count,
                total_count = excluded.total_count,
                success_rate = excluded.success_rate,
                last_used_at = excluded.last_used_at
            """,
            (sid, clean_name, json.dumps(clean_steps), dtype, int(success_count), int(total_count), rate, cur_now, cur_now),
        )
    return {
        "skill_id": sid,
        "name": clean_name,
        "steps": clean_steps,
        "decision_type": dtype,
        "success_rate": rate,
    }


def list_skills(db_path: str | None = None) -> list[dict[str, Any]]:
    with _db_connection(db_path) as conn:
        _ensure_memory_tables(conn)
        rows = conn.execute(
            "SELECT skill_id, name, steps, decision_type, success_count, total_count, success_rate, created_at, last_used_at FROM skills ORDER BY success_rate DESC, last_used_at DESC"
        ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            try:
                steps = json.loads(r["steps"] or "[]")
            except Exception:
                steps = []
            out.append(
                {
                    "skill_id": str(r["skill_id"]),
                    "name": str(r["name"]),
                    "steps": [str(s) for s in steps],
                    "decision_type": str(r["decision_type"]),
                    "success_count": int(r["success_count"]),
                    "total_count": int(r["total_count"]),
                    "success_rate": float(r["success_rate"]),
                }
            )
        return out


def get_skill_by_id(skill_id: str, db_path: str | None = None) -> dict[str, Any] | None:
    for sk in list_skills(db_path=db_path):
        if sk["skill_id"] == skill_id:
            return sk
    return None


def detect_and_store_skills_from_history(
    consecutive_required: int = SKILL_CONSECUTIVE_RUNS,
    now: float | None = None,
    db_path: str | None = None,
) -> list[dict[str, Any]]:
    """
    Scans verified actions joined with outcomes; when a 2-6 action routine verifies
    successfully 5 times in a row, stores it in the skills library.
    """
    with _db_connection(db_path) as conn:
        _ensure_memory_tables(conn)
        rows = conn.execute(
            """
            SELECT a.action, a.target, o.verified
            FROM actions a
            JOIN outcomes o ON o.action_id = a.id
            WHERE a.source != 'shadow_prediction'
            ORDER BY a.id ASC
            LIMIT 120
            """
        ).fetchall()

    seq: list[tuple[str, bool]] = []
    for r in rows:
        act = str(r["action"] or "").strip()
        tgt = str(r["target"] or "").strip()
        canonical = f"upgrade:{tgt}" if (act == "upgrade" and tgt) else act
        if canonical:
            seq.append((canonical, bool(r["verified"])))

    stored: list[dict[str, Any]] = []
    n = len(seq)
    for length in range(SKILL_MIN_LEN, SKILL_MAX_LEN + 1):
        need = length * int(consecutive_required)
        if n < need:
            continue
        tail = seq[-need:]
        if not all(ver for _, ver in tail):
            continue
        actions_only = [act for act, _ in tail]
        first_chunk = actions_only[:length]
        if all(actions_only[i * length : (i + 1) * length] == first_chunk for i in range(1, int(consecutive_required))):
            skill = upsert_skill(
                name=f"Routine: {' -> '.join(first_chunk)}",
                steps=first_chunk,
                success_rate=1.0,
                success_count=consecutive_required,
                total_count=consecutive_required,
                now=now,
                db_path=db_path,
            )
            if skill:
                stored.append(skill)
    return stored
