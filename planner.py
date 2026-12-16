import json
import logging
import math
import os
import re
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from brain_lock import BUILDING_WHITELIST, get_data_dir
from game_state import (
    GameState,
    get_recent_outcomes,
    log_planner_decision,
)
from memory import (
    list_skills,
    retrieve_top_rule_texts,
)

_DEFAULT_DATA_DIR = get_data_dir()
DATA_DIR = _DEFAULT_DATA_DIR

OLLAMA_CHAT_URL = "http://127.0.0.1:11434/api/chat"
DEFAULT_PLANNER_TIMEOUT = 20.0
DEFAULT_PLANNER_TEMPERATURE = 0.2
MIN_PLAN_CONFIDENCE = 0.5
MAX_REASON_LENGTH = 200

DEFAULT_PLAYBOOK_RULES: tuple[str, ...] = (
    "Prioritize Castle and its prerequisites whenever builders are idle.",
    "Never spend premium currency (gems).",
    "Never start Academy research if it blocks a Castle prerequisite.",
    "Never dispatch world marches while wounded troops need healing.",
    "Balance resource gathering, troop training, and non-cooldown upgrades.",
)

PLAN_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "action_id": {"type": "string"},
        "reason": {"type": "string", "maxLength": MAX_REASON_LENGTH},
        "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
    },
    "required": ["action_id", "reason", "confidence"],
    "additionalProperties": False,
}

_EST_BUILDING_SECONDS = {
    "Castle": 1800,
    "Wall": 1200,
    "Academy": 900,
    "Hospital": 600,
    "Warehouse": 480,
}

_logger = logging.getLogger("IKPlanner")


_LAST_OLLAMA_LAUNCH_AT = 0.0
_OLLAMA_LAUNCH_COOLDOWN_SECONDS = 300.0


def ensure_ollama_running(
    *,
    now: float | None = None,
    popen_fn: Any = subprocess.Popen,
    which_fn: Any = shutil.which,
    path_exists: Any = os.path.exists,
    os_name: str | None = None,
) -> bool:
    """Attempts to start local `ollama serve` silently once per cooldown when WinError 10061 occurs."""
    global _LAST_OLLAMA_LAUNCH_AT
    cur_now = float(now if now is not None else time.time())
    if (cur_now - _LAST_OLLAMA_LAUNCH_AT) < _OLLAMA_LAUNCH_COOLDOWN_SECONDS:
        return False
    _LAST_OLLAMA_LAUNCH_AT = cur_now

    exe = which_fn("ollama")
    active_os = os.name if os_name is None else os_name
    if not exe and active_os == "nt":
        local_app = os.environ.get("LOCALAPPDATA", "")
        prog_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        candidates = [
            os.path.join(local_app, "Programs", "Ollama", "ollama.exe") if local_app else "",
            os.path.join(prog_files, "Ollama", "ollama.exe"),
        ]
        for cand in candidates:
            if cand and path_exists(cand):
                exe = cand
                break
    if not exe:
        return False

    try:
        kwargs: dict[str, Any] = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "stdin": subprocess.DEVNULL,
        }
        if active_os == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        _logger.warning("[OLLAMA] Local Ollama server refused connection — starting 'ollama serve' automatically...")
        popen_fn([exe, "serve"], **kwargs)
        return True
    except Exception as exc:
        _logger.debug(f"[OLLAMA] Auto-start skipped: {exc}")
        return False


def _sanitize_model_name(raw: str | None, default: str = "moondream") -> str:
    cleaned = str(raw or "").strip()
    if cleaned and re.fullmatch(r"[A-Za-z0-9._:/-]{1,64}", cleaned) and not cleaned.startswith("-"):
        return cleaned
    return default


def discover_installed_ollama_model(
    preferred: str | None = None,
    *,
    prefer_vision: bool = False,
    tags_url: str = "http://127.0.0.1:11434/api/tags",
    timeout: float = 1.5,
) -> tuple[bool, str | None, list[str]]:
    """Checks local Ollama /api/tags and returns (online, best_model, installed_models)."""
    pref = _sanitize_model_name(preferred, default="moondream")
    try:
        req = urllib.request.Request(tags_url, method="GET")
        with urllib.request.urlopen(req, timeout=float(timeout)) as resp:
            raw = resp.read().decode("utf-8", errors="ignore")
        data = json.loads(raw) if raw else {}
        models = [
            str(m.get("name") or "").strip()
            for m in (data.get("models") or [])
            if isinstance(m, dict) and str(m.get("name") or "").strip()
        ]
        if not models:
            return True, pref, []
        pref_base = pref.split(":")[0].lower()
        for m in models:
            if m == pref or m.split(":")[0].lower() == pref_base:
                return True, m, models
        if prefer_vision:
            vision_hints = ("moondream", "qwen2.5vl", "qwen3-vl", "llama3.2-vision", "minicpm-v", "llava", "bakllava")
            for hint in vision_hints:
                for m in models:
                    if hint in m.lower():
                        return True, m, models
        return True, models[0], models
    except Exception:
        return False, None, []


def read_planner_config(config_path: str | None = None) -> dict[str, Any]:
    """Reads planner settings (use_ollama_planner + model) from launcher_config.json."""
    cfg_dir = DATA_DIR if DATA_DIR != _DEFAULT_DATA_DIR else get_data_dir()
    cfg = config_path or os.path.join(cfg_dir, "launcher_config.json")
    defaults = {"use_ollama_planner": True, "model": "moondream"}
    if not os.path.exists(cfg):
        return defaults
    try:
        raw = json.loads(Path(cfg).read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return defaults
        return {
            "use_ollama_planner": bool(raw.get("use_ollama_planner", True)),
            "model": _sanitize_model_name(raw.get("planner_model") or raw.get("vision_model"), default="moondream"),
        }
    except Exception:
        return defaults


def _state_field(game_state: GameState | dict[str, Any] | None, name: str, default: Any = None) -> Any:
    if game_state is None:
        return default
    if isinstance(game_state, dict):
        return game_state.get(name, default)
    return getattr(game_state, name, default)


def _compute_effective_building_score(b_name: str, brain: dict[str, Any] | None) -> float:
    b = brain if isinstance(brain, dict) else {}
    scores = b.get("building_scores") or {}
    prereqs = b.get("prerequisites") or {}
    base = float(scores.get(b_name, 0.0))
    dep_bonus = 0.0
    if isinstance(prereqs, dict):
        for dep, reqs in prereqs.items():
            if dep != b_name and isinstance(reqs, list) and b_name in reqs and float(scores.get(dep, 0.0)) >= 7.0:
                dep_bonus += 0.5
    return round(min(12.0, base + min(2.0, dep_bonus)), 2)


def enumerate_legal_actions(
    game_state: GameState | dict[str, Any] | None,
    brain: dict[str, Any] | None,
    now: float | None = None,
    skills: list[dict[str, Any]] | None = None,
    db_path: str | None = None,
) -> list[dict[str, Any]]:
    """
    Returns legal actions [{id, type, target, est_seconds, cost_summary}] built ONLY from
    detected idle builders, available queues, free march slots, and non-cooldown buildings.
    """
    cur_now = float(now if now is not None else time.time())
    b = brain if isinstance(brain, dict) else {}
    cooldowns = b.get("cooldowns") or {}
    active_timers = b.get("active_timers") or {}

    def _is_timer_active(name: str) -> bool:
        entry = active_timers.get(name)
        if not isinstance(entry, dict):
            return False
        dur = int(entry.get("duration") or 0)
        started = float(entry.get("started_at") or cur_now)
        return (started + dur - cur_now) > 0

    legal: list[dict[str, Any]] = []

    # 1. Idle builders -> non-cooldown, non-upgrading whitelisted buildings
    builder_slots = _state_field(game_state, "builder_slots", []) or []
    has_idle_builder = any(
        isinstance(slot, dict) and bool(slot.get("idle")) and int(slot.get("seconds_left") or 0) <= 0
        for slot in builder_slots
    )
    if has_idle_builder:
        near_cap = {str(r).lower() for r in (_state_field(game_state, "resources_near_cap", []) or [])}
        building_candidates: list[tuple[float, int, dict[str, Any]]] = []
        for idx, b_name in enumerate(BUILDING_WHITELIST):
            if _is_timer_active(b_name):
                continue
            if float(cooldowns.get(b_name, 0.0) or 0.0) > cur_now:
                continue
            eff = _compute_effective_building_score(b_name, b)
            cap_note = f"; cap_near={','.join(sorted(near_cap))}" if near_cap else ""
            item = {
                "id": f"upgrade:{b_name}",
                "type": "builders",
                "target": b_name,
                "est_seconds": int(_EST_BUILDING_SECONDS.get(b_name, 360)),
                "cost_summary": f"standard resources (0 gems){cap_note}",
            }
            building_candidates.append((eff, idx, item))
        building_candidates.sort(key=lambda tup: (-tup[0], tup[1]))
        legal.extend(item for _, _, item in building_candidates)

    # 2. Available troop & research queues
    troop_queues = _state_field(game_state, "troop_queues", {}) or {}
    queue_specs = (
        ("Train Troops", "train", "troops", 300, "food/wood/iron (0 gems)"),
        ("Heal Wounded", "heal", "troops", 120, "food/wood/iron (0 gems)"),
        ("Academy Research", "research", "research", 600, "standard resources (0 gems)"),
    )
    for q_key, act_id, dtype, est_sec, cost_txt in queue_specs:
        q_info = troop_queues.get(q_key)
        if not isinstance(q_info, dict):
            continue
        is_idle = bool(q_info.get("idle")) and int(q_info.get("seconds_left") or 0) <= 0
        if is_idle and not _is_timer_active(q_key):
            legal.append(
                {
                    "id": act_id,
                    "type": dtype,
                    "target": q_key,
                    "est_seconds": est_sec,
                    "cost_summary": cost_txt,
                }
            )

    # 3. Free march slots -> world actions
    march_free = int(_state_field(game_state, "march_slots_free", 0) or 0)
    if march_free > 0:
        legal.append(
            {
                "id": "gather",
                "type": "world",
                "target": "Resource Gathering",
                "est_seconds": 900,
                "cost_summary": "1 march slot (0 gems)",
            }
        )
        legal.append(
            {
                "id": "gnome_hunt",
                "type": "world",
                "target": "Gnome Hunting",
                "est_seconds": 180,
                "cost_summary": "1 march slot + AP (0 gems)",
            }
        )

    # 4. Stored verified skills whose constituent steps are all currently legal
    primitive_by_id = {a["id"]: a for a in legal}
    if skills is None:
        try:
            skill_list = list_skills(db_path=db_path)
        except Exception:
            skill_list = []
    else:
        skill_list = list(skills)
    for sk in skill_list:
        if not isinstance(sk, dict):
            continue
        steps = [str(s) for s in (sk.get("steps") or []) if str(s)]
        if len(steps) < 2 or not all(st in primitive_by_id for st in steps):
            continue
        est_total = sum(int(primitive_by_id[st].get("est_seconds") or 0) for st in steps)
        rate = float(sk.get("success_rate") or 1.0)
        legal.append(
            {
                "id": str(sk["skill_id"]),
                "type": str(sk.get("decision_type") or "general"),
                "target": str(sk.get("name") or sk["skill_id"]),
                "est_seconds": est_total,
                "cost_summary": f"skill steps={','.join(steps)} (rate={rate:.0%}, 0 gems)",
            }
        )

    return legal


def build_prompt(
    state: GameState | dict[str, Any] | None,
    legal_actions: list[dict[str, Any]],
    top_playbook_rules: list[str] | tuple[str, ...] | None = None,
    last_10_outcomes: list[dict[str, Any]] | None = None,
) -> str:
    """Builds a compact planning prompt containing state, rules, recent outcomes, and legal actions."""
    builder_slots = _state_field(state, "builder_slots", []) or []
    idle_builders = sum(1 for s in builder_slots if isinstance(s, dict) and s.get("idle"))
    troop_queues = _state_field(state, "troop_queues", {}) or {}
    free_queues = [k for k, v in troop_queues.items() if isinstance(v, dict) and v.get("idle")]
    wounded_flag = _state_has_wounded_troops(state)
    resources = _state_field(state, "resources", {}) or {}
    near_cap = _state_field(state, "resources_near_cap", []) or []
    march_free = int(_state_field(state, "march_slots_free", 0) or 0)
    open_prereqs = _state_field(state, "open_prerequisites", {}) or {}
    screen_type = str(_state_field(state, "screen_type", "unknown") or "unknown")

    rules = list(top_playbook_rules or DEFAULT_PLAYBOOK_RULES)[:6]
    outcomes = list(last_10_outcomes or [])[:10]

    lines = [
        f"State: screen={screen_type}, idle_builders={idle_builders}/{len(builder_slots)}, "
        f"free_queues={free_queues or ['none']}, march_free={march_free}, wounded={wounded_flag}, "
        f"res={resources}, near_cap={near_cap}, open_prereqs={open_prereqs}",
        "Rules:",
    ]
    for r in rules:
        lines.append(f"- {str(r).strip()[:120]}")

    lines.append("LastOutcomes:")
    if outcomes:
        for out in outcomes:
            act = out.get("action", "")
            tgt = out.get("target", "")
            ver = bool(out.get("verified", False))
            note = str(out.get("notes") or "")[:60]
            lines.append(f"- {act}({tgt}) verified={ver} {note}".strip())
    else:
        lines.append("- none")

    lines.append("LegalActions:")
    for act in legal_actions:
        lines.append(
            f"- {act['id']} | type={act['type']} | target={act['target']} | est={act['est_seconds']}s | cost={act['cost_summary']}"
        )

    lines.append(
        "Pick ONE action_id from LegalActions. Return JSON {action_id, reason (<=200 chars), confidence (0..1)}. "
        "Never invent action_id or coordinates."
    )
    return "\n".join(lines)


def _strip_json_fences(raw_text: str) -> str:
    txt = str(raw_text or "").strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```(?:json)?\s*", "", txt, flags=re.IGNORECASE)
        txt = re.sub(r"\s*```$", "", txt)
    return txt.strip()


def call_ollama_plan(
    prompt: str,
    model: str | None = None,
    temperature: float = DEFAULT_PLANNER_TEMPERATURE,
    timeout: float = DEFAULT_PLANNER_TIMEOUT,
    url: str = OLLAMA_CHAT_URL,
    config_path: str | None = None,
) -> dict[str, Any]:
    """Calls POST /api/chat on local Ollama with structured JSON schema output."""
    cfg = read_planner_config(config_path)
    chosen_model = _sanitize_model_name(model or cfg.get("model"), default="moondream")
    payload = {
        "model": chosen_model,
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are an Infinity Kingdom strategic action selector. Choose strictly one action_id "
                    "from LegalActions and respond only with JSON matching the schema."
                ),
            },
            {"role": "user", "content": prompt},
        ],
        "stream": False,
        "format": PLAN_JSON_SCHEMA,
        "options": {"temperature": float(temperature)},
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=float(timeout)) as resp:
        raw_body = resp.read().decode("utf-8", errors="ignore")

    envelope = json.loads(raw_body)
    if not isinstance(envelope, dict):
        raise ValueError("Ollama response envelope is not a JSON object")

    msg = envelope.get("message")
    if isinstance(msg, dict) and "content" in msg:
        content = msg.get("content")
    elif "response" in envelope:
        content = envelope.get("response")
    elif {"action_id", "confidence"}.issubset(envelope.keys()):
        content = envelope
    else:
        raise ValueError("Ollama /api/chat response missing message.content")

    if isinstance(content, dict):
        parsed = content
    else:
        parsed = json.loads(_strip_json_fences(str(content or "")))
    if not isinstance(parsed, dict):
        raise ValueError("Parsed plan JSON is not an object")
    return parsed


def _state_has_wounded_troops(game_state: GameState | dict[str, Any] | None) -> bool:
    if game_state is None:
        return False
    troop_queues = _state_field(game_state, "troop_queues", {}) or {}
    heal_q = troop_queues.get("Heal Wounded")
    if isinstance(heal_q, dict):
        if heal_q.get("has_wounded") or int(heal_q.get("wounded") or 0) > 0:
            return True
    resources = _state_field(game_state, "resources", {}) or {}
    if isinstance(resources, dict) and int(resources.get("wounded") or 0) > 0:
        return True
    return bool(_state_field(game_state, "wounded_troops", False))


def validate_plan(
    plan: dict[str, Any] | None,
    legal_actions: list[dict[str, Any]],
    game_state: GameState | dict[str, Any] | None = None,
    brain: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    """Validates chosen action_id membership, confidence >= 0.5, no coordinates, and domain safety rules."""
    if not isinstance(plan, dict):
        return False, "invalid_plan_type"

    if any(k in plan for k in ("x", "y", "scaled_x", "scaled_y", "coords")):
        return False, "forbidden_coordinate_output"

    action_id = str(plan.get("action_id") or "").strip()
    legal_by_id = {str(a["id"]): a for a in legal_actions if isinstance(a, dict) and "id" in a}
    if not action_id or action_id not in legal_by_id:
        return False, f"illegal_action_id:{action_id or 'empty'}"

    try:
        confidence = float(plan.get("confidence"))
    except (TypeError, ValueError):
        return False, "invalid_confidence"
    if not math.isfinite(confidence) or confidence < MIN_PLAN_CONFIDENCE or confidence > 1.0:
        return False, f"confidence_below_threshold:{confidence}"

    reason = str(plan.get("reason") or "").strip()
    if len(reason) > MAX_REASON_LENGTH:
        return False, "reason_exceeds_200_chars"

    chosen_action = legal_by_id[action_id]
    cost_text = str(chosen_action.get("cost_summary") or "")
    combined_text = f"{cost_text} {reason}"

    # Rule 1: No premium currency spend (0 gems allowed; positive gem spend or buy-with-gems rejected)
    if chosen_action.get("uses_premium_currency") or re.search(
        r"\b([1-9]\d*\s*gems?|spend\s+gems?|use\s+gems?|buy\s+with\s+gems?|premium\s+currency)\b",
        combined_text,
        re.IGNORECASE,
    ):
        return False, "rule_violation:premium_currency_spend"

    skill_steps: list[str] = []
    if action_id.startswith("skill:"):
        m_steps = re.search(r"skill steps=([^(\s]+)", cost_text)
        if m_steps:
            skill_steps = [s.strip() for s in m_steps.group(1).split(",") if s.strip()]

    # Rule 2: No research that blocks a Castle prerequisite
    if chosen_action.get("type") == "research" or action_id == "research" or "research" in skill_steps:
        b_prereqs = (brain.get("prerequisites") or {}) if isinstance(brain, dict) else {}
        s_prereqs = _state_field(game_state, "open_prerequisites", {}) or {}
        castle_reqs = []
        for src_map in (s_prereqs, b_prereqs):
            if isinstance(src_map, dict) and isinstance(src_map.get("Castle"), list):
                for req in src_map["Castle"]:
                    if req not in castle_reqs:
                        castle_reqs.append(str(req))
        if castle_reqs and (
            any(a.get("target") in castle_reqs for a in legal_actions)
            or "Academy" in castle_reqs
            or "Castle" in s_prereqs
        ):
            return False, "rule_violation:research_blocks_castle_prerequisite"

    # Rule 3: No march with wounded troops
    if (
        chosen_action.get("type") == "world"
        or action_id in ("gather", "gnome_hunt")
        or any(st in ("gather", "gnome_hunt") for st in skill_steps)
    ):
        if _state_has_wounded_troops(game_state):
            return False, "rule_violation:march_with_wounded_troops"

    return True, "valid"


def select_fallback_action(
    legal_actions: list[dict[str, Any]],
    brain: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Selects highest-priority legal action using the existing RL brain score tables."""
    if not legal_actions:
        return None
    b = brain if isinstance(brain, dict) else {}
    t_scores = b.get("task_scores") or {}

    def _score_action(idx: int, act: dict[str, Any]) -> tuple[float, int]:
        aid = str(act.get("id") or "")
        tgt = str(act.get("target") or "")
        if aid.startswith("upgrade:"):
            return (_compute_effective_building_score(tgt, b), -idx)
        return (float(t_scores.get(tgt, 5.0)), -idx)

    best_idx, best_act = max(enumerate(legal_actions), key=lambda pair: _score_action(pair[0], pair[1]))
    return dict(best_act)


def plan_next_action(
    game_state: GameState | dict[str, Any] | None,
    brain: dict[str, Any] | None,
    legal_actions: list[dict[str, Any]] | None = None,
    top_playbook_rules: list[str] | tuple[str, ...] | None = None,
    last_10_outcomes: list[dict[str, Any]] | None = None,
    state_id: int | None = None,
    model: str | None = None,
    timeout: float = DEFAULT_PLANNER_TIMEOUT,
    url: str = OLLAMA_CHAT_URL,
    config_path: str | None = None,
    db_path: str | None = None,
    log_to_db: bool = True,
) -> dict[str, Any]:
    """
    Plans the next action via Ollama structured output, validates against safety rules,
    falls back deterministically on failure/timeout/offline/invalid output, and logs to SQLite.
    """
    actions = list(legal_actions) if legal_actions is not None else enumerate_legal_actions(game_state, brain)
    if not actions:
        return {
            "chosen": "",
            "chosen_type": "",
            "chosen_target": "",
            "reason": "no_legal_actions",
            "confidence": 0.0,
            "fallback_used": True,
            "decision_id": None,
        }

    cfg = read_planner_config(config_path)
    chosen_model = _sanitize_model_name(model or cfg.get("model"), default="moondream")
    if last_10_outcomes is None and log_to_db:
        try:
            outcomes_ctx = get_recent_outcomes(limit=10, db_path=db_path)
        except Exception:
            outcomes_ctx = []
    else:
        outcomes_ctx = list(last_10_outcomes or [])

    if top_playbook_rules is None and log_to_db:
        try:
            q_txt = (
                f"screen={_state_field(game_state, 'screen_type', 'unknown')} "
                f"prereqs={_state_field(game_state, 'open_prerequisites', {})} "
                f"actions={[a['id'] for a in actions[:8]]}"
            )
            playbook_ctx = retrieve_top_rule_texts(q_txt, top_k=5, db_path=db_path, config_path=config_path)
        except Exception:
            playbook_ctx = None
    else:
        playbook_ctx = top_playbook_rules

    prompt = build_prompt(game_state, actions, top_playbook_rules=playbook_ctx, last_10_outcomes=outcomes_ctx)
    t0 = time.monotonic()
    fallback_reason = ""
    raw_plan: dict[str, Any] | None = None

    try:
        raw_plan = call_ollama_plan(
            prompt,
            model=chosen_model,
            timeout=timeout,
            url=url,
            config_path=config_path,
        )
        ok, val_reason = validate_plan(raw_plan, actions, game_state=game_state, brain=brain)
        if not ok:
            fallback_reason = f"validation_failed:{val_reason}"
    except (TimeoutError, socket.timeout) as exc:
        fallback_reason = f"ollama_timeout:{exc}"
    except urllib.error.URLError as exc:
        reason_obj = getattr(exc, "reason", exc)
        if isinstance(reason_obj, (TimeoutError, socket.timeout)) or "timed out" in str(reason_obj).lower():
            fallback_reason = f"ollama_timeout:{reason_obj}"
        else:
            fallback_reason = f"ollama_offline:{reason_obj}"
    except (json.JSONDecodeError, ValueError, TypeError) as exc:
        fallback_reason = f"invalid_json:{exc}"
    except Exception as exc:
        fallback_reason = f"ollama_error:{exc}"

    latency_ms = int(round((time.monotonic() - t0) * 1000.0))
    legal_by_id = {str(a["id"]): a for a in actions}

    if not fallback_reason and raw_plan is not None:
        chosen_id = str(raw_plan["action_id"]).strip()
        chosen_act = legal_by_id[chosen_id]
        reason_txt = str(raw_plan.get("reason") or "ollama_plan")[:MAX_REASON_LENGTH]
        conf_val = round(float(raw_plan["confidence"]), 4)
        fallback_used = False
        _logger.info(
            f"[PLANNER] Chose '{chosen_id}' (type={chosen_act['type']}, conf={conf_val:.2f}): {reason_txt}"
        )
    else:
        fb = select_fallback_action(actions, brain)
        chosen_act = fb or actions[0]
        chosen_id = str(chosen_act["id"])
        reason_txt = f"fallback({fallback_reason})"[:MAX_REASON_LENGTH]
        conf_val = 0.0
        fallback_used = True
        _logger.warning(f"[PLANNER FALLBACK] {fallback_reason} -> selected '{chosen_id}'")

    decision_id: int | None = None
    if log_to_db:
        try:
            decision_id = log_planner_decision(
                chosen=chosen_id,
                reason=reason_txt,
                confidence=conf_val,
                fallback_used=fallback_used,
                state_id=state_id,
                model=chosen_model,
                latency_ms=latency_ms,
                db_path=db_path,
            )
        except Exception as exc:
            _logger.debug(f"[PLANNER] Failed to log decision to SQLite: {exc}")

    return {
        "chosen": chosen_id,
        "chosen_type": str(chosen_act.get("type") or ""),
        "chosen_target": str(chosen_act.get("target") or ""),
        "reason": reason_txt,
        "confidence": conf_val,
        "fallback_used": fallback_used,
        "fallback_reason": fallback_reason or None,
        "model": chosen_model,
        "latency_ms": latency_ms,
        "decision_id": decision_id,
    }
