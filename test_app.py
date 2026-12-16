import ast
import contextlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from typing import Any
from unittest import mock

import app


# --- Minimal Headless Tkinter / ttk Stub for Full Dashboard Journey Testing ---


class _FakeVar:
    def __init__(self, value=""):
        self._value = value
        self._traces = []

    def get(self):
        return self._value

    def set(self, val):
        self._value = val
        for cb in list(self._traces):
            cb("", "", "write")

    def trace_add(self, _mode, callback):
        self._traces.append(callback)


class _FakeWidget:
    def __init__(self, parent=None, **kwargs):
        self.parent = parent
        self.config = dict(kwargs)
        self.bindings = {}
        self.children = []
        if parent is not None and hasattr(parent, "children"):
            parent.children.append(self)

    def configure(self, **kwargs):
        self.config.update(kwargs)

    config_widget = configure

    def cget(self, key):
        return self.config.get(key)

    def pack(self, **kwargs):
        self.packed = True
        self.pack_kwargs = dict(kwargs)
        return self

    def pack_propagate(self, _flag):
        pass

    def pack_forget(self):
        self.packed = False
        return self

    def place(self, **_kwargs):
        self.place_info = dict(_kwargs)
        return self

    def grid(self, **_kwargs):
        return self

    def columnconfigure(self, *_args, **_kwargs):
        pass

    def bind(self, event, callback):
        self.bindings[event] = callback

    def after(self, _delay_ms, _cb):
        return "job-1"

    def after_cancel(self, _job):
        pass

    def add(self, _child, **_kwargs):
        pass

    def set(self, *_args, **_kwargs):
        pass


class _FakeCanvas(_FakeWidget):
    def __init__(self, parent=None, **kwargs):
        super().__init__(parent, **kwargs)
        self.drawn = []

    def delete(self, _tag):
        self.drawn.clear()

    def create_polygon(self, *args, **kwargs):
        self.drawn.append(("polygon", args, kwargs))
        return len(self.drawn)

    def create_text(self, *args, **kwargs):
        self.drawn.append(("text", args, kwargs))
        return len(self.drawn)

    def create_line(self, *args, **kwargs):
        self.drawn.append(("line", args, kwargs))
        return len(self.drawn)

    def create_oval(self, *args, **kwargs):
        self.drawn.append(("oval", args, kwargs))
        return len(self.drawn)


class _FakeText(_FakeWidget):
    def __init__(self, parent=None, **kwargs):
        super().__init__(parent, **kwargs)
        self.content = ""
        self.tags = {}

    def tag_configure(self, name, **kwargs):
        self.tags[name] = kwargs

    def insert(self, _index, text, _tag=None):
        self.content += text

    def delete(self, start, end):
        if start == "1.0" and end == "end":
            self.content = ""
        else:
            lines = self.content.splitlines(keepends=True)
            cut = int(str(end).split(".")[0]) - 1
            self.content = "".join(lines[cut:])

    def index(self, _spec):
        lines = max(1, len(self.content.splitlines()))
        return f"{lines}.0"

    def see(self, _index):
        pass

    def yview(self, *_args):
        pass


class _FakeTreeview(_FakeWidget):
    def __init__(self, parent=None, **kwargs):
        super().__init__(parent, **kwargs)
        self.headings = {}
        self.columns = {}
        self.tag_styles = {}
        self.items = {}
        self.order = []
        self._sel = ()
        self._seq = 0

    def heading(self, col, **kwargs):
        self.headings[col] = kwargs

    def column(self, col, **kwargs):
        self.columns[col] = kwargs

    def tag_configure(self, tag, **kwargs):
        self.tag_styles[tag] = kwargs

    def insert(self, _parent, _index, values=(), tags=()):
        self._seq += 1
        iid = f"I{self._seq}"
        self.items[iid] = {"values": tuple(values), "tags": tuple(tags)}
        self.order.append(iid)
        return iid

    def get_children(self):
        return tuple(self.order)

    def delete(self, iid):
        self.items.pop(iid, None)
        if iid in self.order:
            self.order.remove(iid)
        if iid in self._sel:
            self._sel = ()

    def selection(self):
        return self._sel

    def selection_set(self, iid):
        self._sel = (iid,)

    def item(self, iid, option=None):
        data = self.items[iid]
        return data[option] if option else data

    def yview(self, *_args):
        return (0.0, 1.0)

    def yview_moveto(self, _pos):
        pass


class _FakeRoot(_FakeWidget):
    def __init__(self):
        super().__init__()
        self.destroyed = False
        self.protocols = {}
        self.scheduled = []

    def title(self, text):
        self.config["title"] = text

    def geometry(self, spec):
        self.config["geometry"] = spec

    def minsize(self, w, h):
        self.config["minsize"] = (w, h)

    def protocol(self, name, cb):
        self.protocols[name] = cb

    def after(self, delay_ms, cb):
        if delay_ms == 0:
            cb()
        else:
            self.scheduled.append((delay_ms, cb))

    def destroy(self):
        self.destroyed = True

    def resizable(self, *_args):
        pass

    def transient(self, *_args):
        pass

    def iconbitmap(self, *_args):
        pass

    def iconphoto(self, *_args):
        pass

    def winfo_exists(self):
        return not self.destroyed

    def lift(self):
        pass

    def focus_force(self):
        pass

    def update_idletasks(self):
        pass

    def winfo_reqwidth(self):
        return 820

    def winfo_screenwidth(self):
        return 1920

    def winfo_screenheight(self):
        return 1080


class _FakeStyle:
    def __init__(self, _root=None):
        self.configured = {}

    def theme_use(self, _name):
        pass

    def configure(self, name, **kwargs):
        self.configured[name] = kwargs

    def map(self, _name, **_kwargs):
        pass


def _make_fake_tk_modules():
    fake_tk = types.SimpleNamespace(
        X="x",
        Y="y",
        BOTH="both",
        LEFT="left",
        RIGHT="right",
        TOP="top",
        BOTTOM="bottom",
        END="end",
        FLAT="flat",
        WORD="word",
        NORMAL="normal",
        DISABLED="disabled",
        HORIZONTAL="horizontal",
        VERTICAL="vertical",
        StringVar=lambda value="": _FakeVar(value),
        BooleanVar=lambda value=False: _FakeVar(bool(value)),
        Frame=_FakeWidget,
        Label=_FakeWidget,
        Button=_FakeWidget,
        Entry=_FakeWidget,
        Checkbutton=_FakeWidget,
        Text=_FakeText,
        Canvas=_FakeCanvas,
        Toplevel=lambda _parent=None: _FakeRoot(),
        PhotoImage=lambda **_kw: object(),
    )
    class _FakeCombobox(_FakeWidget):
        def get(self):
            var = self.config.get("textvariable")
            return var.get() if var is not None else self.config.get("value", "")

        def set(self, val):
            var = self.config.get("textvariable")
            if var is not None:
                var.set(val)
            else:
                self.config["value"] = val

        def trigger_select(self, val):
            self.set(val)
            cb = self.bindings.get("<<ComboboxSelected>>")
            if cb:
                cb(types.SimpleNamespace(widget=self))

    fake_ttk = types.SimpleNamespace(
        Style=_FakeStyle,
        PanedWindow=_FakeWidget,
        Treeview=_FakeTreeview,
        Scrollbar=_FakeWidget,
        Combobox=_FakeCombobox,
        Notebook=_FakeWidget,
    )
    fake_msgbox = types.SimpleNamespace(askyesno=lambda *_a, **_kw: True)
    return fake_tk, fake_ttk, fake_msgbox


# --- Pure Logic Unit Tests ---


class TestPureHelpers(unittest.TestCase):
    def test_sanitize_adb_port(self):
        self.assertEqual(app.sanitize_adb_port("5555"), ("5555", True))
        self.assertEqual(app.sanitize_adb_port("  5565 "), ("5565", True))
        self.assertEqual(app.sanitize_adb_port("0"), ("5555", False))
        self.assertEqual(app.sanitize_adb_port("70000"), ("5555", False))
        self.assertEqual(app.sanitize_adb_port("5555; rm -rf /"), ("5555", False))
        self.assertEqual(app.sanitize_adb_port(""), ("5555", False))

    def test_sanitize_vision_model(self):
        self.assertEqual(app.sanitize_vision_model("moondream"), "moondream")
        self.assertEqual(app.sanitize_vision_model("llava:7b"), "llava:7b")
        self.assertEqual(app.sanitize_vision_model("--evil-flag"), "moondream")
        self.assertEqual(app.sanitize_vision_model("bad model; whoami"), "moondream")
        self.assertEqual(app.sanitize_vision_model("   "), "moondream")

    def test_build_bot_command(self):
        cmd_vis = app.build_bot_command("/venv/python", True, "moondream", reset_first=False, frozen=False)
        self.assertEqual(cmd_vis, ["/venv/python", app.BOT_SCRIPT, "--vision-model", "moondream"])

        cmd_no_vis = app.build_bot_command("/venv/python", False, "moondream", reset_first=True, frozen=False)
        self.assertEqual(cmd_no_vis, ["/venv/python", app.BOT_SCRIPT, "--reset-brain", "--no-vision"])

    def test_frozen_standalone_bundle_commands_and_dispatch(self):
        exe = r"C:\Apps\IK-Agent\IK-Agent.exe"
        self.assertEqual(
            app.build_bot_command(exe, True, "qwen2.5vl:7b", reset_first=True, frozen=True),
            [exe, "--worker-bot", "--reset-brain", "--vision-model", "qwen2.5vl:7b"],
        )
        self.assertEqual(
            app.build_learner_command(exe, frozen=True),
            [exe, "--worker-learner"],
        )
        self.assertEqual(
            app.build_reset_brain_command(exe, frozen=True),
            [exe, "--worker-reset-brain"],
        )

        # In frozen mode, ensure_environment_ready skips venv/pip creation
        msgs = []
        with mock.patch.object(app, "is_frozen_bundle", return_value=True), mock.patch(
            "subprocess.run"
        ) as mock_run:
            result = app.ensure_environment_ready(status_callback=msgs.append)
            self.assertEqual(result, sys.executable)
            mock_run.assert_not_called()
            self.assertTrue(any("Standalone" in m for m in msgs))

        # Worker dispatcher ignores normal GUI invocation and routes --worker-bot cleanly
        self.assertFalse(app.dispatch_worker_mode([]))
        self.assertFalse(app.dispatch_worker_mode(["--unknown-flag"]))
        with mock.patch("runpy.run_path") as mock_run_path:
            handled = app.dispatch_worker_mode(["--worker-bot", "--no-vision"])
            self.assertTrue(handled)
            mock_run_path.assert_called_once_with(app.BOT_SCRIPT, run_name="__main__")
            self.assertEqual(sys.argv, [app.BOT_SCRIPT, "--no-vision"])

        with mock.patch("runpy.run_path") as mock_run_path:
            handled_vid = app.dispatch_worker_mode(["--worker-learn-video", "demo.mp4"])
            self.assertTrue(handled_vid)
            mock_run_path.assert_called_once_with(app.LEARN_VIDEO_SCRIPT, run_name="__main__")
            self.assertEqual(sys.argv, [app.LEARN_VIDEO_SCRIPT, "demo.mp4"])

    def test_python_version_check_310_to_312_only(self):
        for ok_ver in ((3, 10, 0), (3, 11, 9), (3, 12, 4)):
            ok, msg = app.check_python_version(ok_ver)
            self.assertTrue(ok, msg)
            self.assertEqual(msg, "")

        for bad_ver in ((3, 9, 18), (3, 13, 0), (3, 14, 7)):
            ok, msg = app.check_python_version(bad_ver)
            self.assertFalse(ok)
            self.assertIn("3.10 - 3.12", msg)

        with mock.patch.object(sys, "version_info", (3, 13, 1)), mock.patch.object(
            app, "_runtime_deps_available", return_value=False
        ), mock.patch.object(app, "tk", None), self.assertRaises(SystemExit) as ctx:
            app.enforce_supported_python_version()
        self.assertEqual(ctx.exception.code, 1)

        with mock.patch.object(sys, "version_info", (3, 14, 7)), mock.patch.object(
            app, "_runtime_deps_available", return_value=True
        ):
            app.enforce_supported_python_version()

    def test_reexec_with_venv_if_needed(self):
        fake_venv_py = os.path.join(app.VENV_DIR, "Scripts", "python.exe")
        fake_venv_pyw = os.path.join(app.VENV_DIR, "Scripts", "pythonw.exe")
        # Already inside venv -> no reexec
        with mock.patch.object(app, "VENV_PYTHON", fake_venv_py), mock.patch.object(
            app, "VENV_PYTHONW", fake_venv_pyw
        ), mock.patch.object(sys, "executable", fake_venv_py), mock.patch(
            "os.path.exists", return_value=True
        ):
            self.assertFalse(app.reexec_with_venv_if_needed())

        # External Python (e.g. system 3.14) delegates to healthy venv Python
        probe_ok = subprocess.CompletedProcess(args=[], returncode=0)
        child_ok = subprocess.CompletedProcess(args=[], returncode=0)
        with mock.patch.object(app, "VENV_PYTHON", fake_venv_py), mock.patch.object(
            app, "VENV_PYTHONW", fake_venv_pyw
        ), mock.patch.object(sys, "executable", r"C:\Python314\python.exe"), mock.patch.object(
            sys, "argv", ["app.py", "--demo"]
        ), mock.patch.dict(os.environ, {}, clear=False), mock.patch(
            "os.path.exists", return_value=True
        ), mock.patch("subprocess.run", side_effect=[probe_ok, child_ok]) as mock_run:
            os.environ.pop("IK_AGENT_VENV_REEXEC", None)
            with self.assertRaises(SystemExit) as ctx:
                app.reexec_with_venv_if_needed()
            self.assertEqual(ctx.exception.code, 0)
            self.assertEqual(mock_run.call_count, 2)
            relaunch_cmd = mock_run.call_args_list[1][0][0]
            self.assertEqual(relaunch_cmd[0], fake_venv_py)
            self.assertEqual(relaunch_cmd[1], os.path.abspath(app.__file__))
            self.assertEqual(relaunch_cmd[2:], ["--demo"])
            relaunch_env = mock_run.call_args_list[1][1]["env"]
            self.assertEqual(relaunch_env["IK_AGENT_VENV_REEXEC"], "1")

    def test_frozen_meipass_and_appdata_resolution(self):
        extra_mods = {}
        if importlib.util.find_spec("psutil") is None:
            extra_mods["psutil"] = types.SimpleNamespace(pid_exists=lambda _pid: True)

        with mock.patch.dict(sys.modules, extra_mods):
            import brain_lock

            with tempfile.TemporaryDirectory() as tmpdir:
                meipass = os.path.join(tmpdir, "_internal")
                appdata = os.path.join(tmpdir, "Roaming")
                os.makedirs(meipass, exist_ok=True)
                with mock.patch.object(sys, "frozen", True, create=True), mock.patch.object(
                    sys, "_MEIPASS", meipass, create=True
                ), mock.patch.dict(os.environ, {"APPDATA": appdata}):
                    self.assertEqual(app._resolve_base_dir(), meipass)
                    self.assertEqual(brain_lock.get_bundle_dir(), meipass)
                    data_dir = app._resolve_data_dir()
                    bl_data_dir = brain_lock.get_data_dir()
                    self.assertEqual(data_dir, bl_data_dir)
                    self.assertTrue(os.path.isdir(data_dir))
                    if os.name == "nt":
                        self.assertEqual(data_dir, os.path.join(appdata, "IK-Agent"))

    def test_extract_stats_handles_all_seven_keys_and_bad_values(self):
        brain = {
            "stats": {
                "cycles": 14,
                "upgrades_started": 5,
                "troops_trained": 9,
                "research_started": 3,
                "healing_cycles": 2,
                "resources_farmed": 11,
                "gnomes_hunted": -4,
            }
        }
        stats = app.extract_stats(brain)
        self.assertEqual(stats["cycles"], 14)
        self.assertEqual(stats["healing_cycles"], 2)
        self.assertEqual(stats["gnomes_hunted"], 0)
        self.assertEqual(len(stats), 7)

    def test_format_cooldown(self):
        now = 1000.0
        self.assertEqual(app.format_cooldown(None, now=now), (False, "Ready"))
        self.assertEqual(app.format_cooldown(999.0, now=now), (False, "Ready"))
        self.assertEqual(app.format_cooldown(1045.0, now=now), (True, "Cooldown 45s"))
        self.assertEqual(app.format_cooldown(1000.0 + 185, now=now), (True, "Cooldown 3m 05s"))
        self.assertEqual(app.format_cooldown(1000.0 + 3720, now=now), (True, "Cooldown 1h 02m"))

    def test_building_rows_ranking_cooldown_prereqs_filter_sort(self):
        now = 2000.0
        brain = {
            "building_scores": {
                "Castle": 10.0,
                "Wall": 8.5,
                "Farm": -1.5,
                "Academy": 8.0,
            },
            "cooldowns": {"Wall": now + 600},
            "prerequisites": {"Castle": ["Wall", "Academy"]},
        }
        rows = app.build_building_rows(brain, now=now)
        self.assertEqual([r["name"] for r in rows], ["Castle", "Wall", "Academy", "Farm"])
        self.assertEqual(rows[0]["rank"], 1)
        self.assertEqual(rows[0]["status_text"], "Needs Wall, Academy")
        self.assertEqual(rows[1]["cooldown_active"], True)
        self.assertEqual(rows[1]["tag"], "cooldown")
        self.assertEqual(rows[3]["tag"], "score_neg")

        filtered = app.build_building_rows(brain, search="acad", now=now)
        # Matches Academy directly AND Castle (because Academy is a prerequisite of Castle)
        self.assertEqual([r["name"] for r in filtered], ["Castle", "Academy"])

        asc = app.build_building_rows(brain, sort_mode="score_asc", now=now)
        self.assertEqual(asc[0]["name"], "Farm")

        alpha = app.build_building_rows(brain, sort_mode="name_asc", now=now)
        self.assertEqual([r["name"] for r in alpha], ["Academy", "Castle", "Farm", "Wall"])

    def test_task_rows_and_log_classification_and_filtering(self):
        now = 5000.0
        brain = {
            "task_scores": {"Alliance Help": 10.0, "Train Troops": 9.0, "Gnome Hunting": 7.0},
            "active_timers": {
                "Train Troops": {"started_at": now - 600, "ends_at": now + 600, "duration": 1200}
            },
        }
        trows = app.build_task_rows(brain, sort_mode="timer_asc", now=now)
        self.assertEqual([r["name"] for r in trows], ["Train Troops", "Alliance Help", "Gnome Hunting"])
        self.assertTrue(trows[0]["timer_active"])
        self.assertEqual(trows[0]["timer_text"], "10m 00s")
        self.assertEqual(trows[0]["progress_pct"], 50)
        self.assertIn("50%", trows[0]["progress_bar"])
        self.assertTrue(trows[0]["status_text"].startswith("Active · Done "))
        self.assertEqual(trows[1]["timer_text"], "—")
        self.assertEqual(trows[1]["progress_bar"], "—")

    def test_timer_formatting_progress_bar_and_learned_rows(self):
        now = 10000.0
        self.assertEqual(app.format_timer_remaining(None, now=now), (False, "—", 0, "", 0))
        self.assertEqual(
            app.format_timer_remaining({"started_at": now - 100, "ends_at": now - 1, "duration": 100}, now=now),
            (False, "—", 0, "", 0),
        )
        active, cd, pct, eta, rem = app.format_timer_remaining(
            {"started_at": now - 2700, "ends_at": now + 900, "duration": 3600}, now=now
        )
        self.assertTrue(active)
        self.assertEqual(cd, "15m 00s")
        self.assertEqual(pct, 75)
        self.assertEqual(rem, 900)
        self.assertTrue(eta.startswith("Done "))
        self.assertEqual(app.progress_bar(75, True), "██████░░ 75%")
        self.assertEqual(app.progress_bar(75, False), "—")

        active_h, cd_h, _, _, _ = app.format_timer_remaining(
            {"started_at": now - 100, "ends_at": now + 3665, "duration": 3765}, now=now
        )
        self.assertTrue(active_h)
        self.assertEqual(cd_h, "01:01:05")

        active_d, cd_d, _, _, _ = app.format_timer_remaining(
            {"started_at": now - 100, "ends_at": now + 90000, "duration": 90100}, now=now
        )
        self.assertTrue(active_d)
        self.assertEqual(cd_d, "1d 01:00")

        brain = {
            "learned_events": [
                {"name": "Wall", "kind": "building", "note": "Needed by Castle (+2.5)", "ts": now - 60},
                {"name": "Gate Wall", "kind": "building", "note": "New building learned (+2.5)", "ts": now - 45},
                {"name": "Wall", "kind": "building", "note": "Needed by Castle (+2.5)", "ts": now - 40},
                {"name": "Wall", "kind": "building", "note": "Learned from your play (+2.5)", "ts": now - 35},
                {"name": "Train Troops", "kind": "task", "note": "Learned from your play (+1.0)", "ts": now - 30},
                {"name": "Academy", "kind": "building", "note": "Upgrade verified (+1.5)", "ts": now},
            ]
        }
        b_learned = app.build_learned_rows(brain, kind_filter="building")
        # Wall -> Wall-2, Gate Wall keeps its distinct name, repeated same-note Wall collapsed, second distinct Wall -> Wall-3, Academy -> Academy-2
        self.assertEqual([e["name"] for e in b_learned], ["Wall-2", "Gate Wall", "Wall-3", "Academy-2"])
        t_learned = app.build_learned_rows(brain, kind_filter="task")
        self.assertEqual([e["name"] for e in t_learned], ["Train Troops-2"])

    def test_brain_lock_active_timers_and_learned_events_whitelist_and_speedup(self):
        extra_mods = {}
        if importlib.util.find_spec("psutil") is None:
            extra_mods["psutil"] = types.SimpleNamespace(pid_exists=lambda _pid: True)

        with mock.patch.dict(sys.modules, extra_mods):
            import brain_lock

            with tempfile.TemporaryDirectory() as tmpdir:
                tmp_brain = os.path.join(tmpdir, "agent_brain.json")
                tmp_default = os.path.join(tmpdir, "agent_brain.default.json")
                tmp_lock = os.path.join(tmpdir, "agent_brain.json.lock")
                with mock.patch.object(brain_lock, "BRAIN_FILE", tmp_brain), mock.patch.object(
                    brain_lock, "DEFAULT_BRAIN_FILE", tmp_default
                ), mock.patch.object(brain_lock, "LOCK_FILE", tmp_lock):
                    # Save valid building + task timer + bogus OCR garbage key
                    snap1 = brain_lock.save_brain(
                        active_timers_update={"Castle": 3600, "Train Troops": 900, "Random OCR Junk": 500},
                        learned_events_append=[
                            {"name": "Wall", "kind": "building", "note": "Needed by Castle (+2.5)"},
                            {"name": "Gate Wall", "kind": "building", "note": "New building learned (+2.5)"},
                            {"name": "Bogus Label", "kind": "building", "note": "Should be ignored"},
                        ],
                    )
                    self.assertIn("Castle", snap1["active_timers"])
                    self.assertIn("Train Troops", snap1["active_timers"])
                    self.assertNotIn("Random OCR Junk", snap1["active_timers"])
                    # Gate Wall must NOT leak into whitelisted building_scores
                    self.assertNotIn("Gate Wall", snap1["building_scores"])
                    self.assertEqual([e["name"] for e in snap1["learned_events"]], ["Wall-2", "Gate Wall"])

                    orig_started = snap1["active_timers"]["Castle"]["started_at"]
                    orig_duration = snap1["active_timers"]["Castle"]["duration"]

                    # Speedup reduces remaining time -> started_at & max duration must be preserved!
                    # Repeating identical Wall+note deduplicates; distinct Wall+note becomes Wall-3; Academy becomes Academy-2.
                    snap2 = brain_lock.save_brain(
                        active_timers_update={"Castle": 2400},
                        learned_events_append=[
                            {"name": "Wall", "kind": "building", "note": "Needed by Castle (+2.5)"},
                            {"name": "Wall", "kind": "building", "note": "Learned from your play (+2.5)"},
                            {"name": "Academy", "kind": "building", "note": "Upgrade verified (+1.5)"},
                        ],
                    )
                    self.assertEqual(snap2["active_timers"]["Castle"]["started_at"], orig_started)
                    self.assertGreaterEqual(snap2["active_timers"]["Castle"]["duration"], orig_duration)
                    self.assertEqual(
                        [e["name"] for e in snap2["learned_events"]],
                        ["Wall-2", "Gate Wall", "Wall-3", "Academy-2"],
                    )

        self.assertEqual(app.classify_log_line("2026-12-13 10:00:00 [ERROR] Boom"), "error")
        self.assertEqual(app.classify_log_line("2026-12-13 10:00:00 [WARNING] Slow"), "warning")
        self.assertEqual(app.classify_log_line("[LEARNED BUILDING] 'Wall' -> 9.0"), "learned")
        self.assertEqual(app.classify_log_line("[LEARNED] You upgraded Wall. Priority is now 9.0."), "learned")
        self.assertEqual(app.classify_log_line("[ADB] Connecting..."), "system")

        entries = [
            ("line1", "info"),
            ("line2", "warning"),
            ("line3", "error"),
            ("line4", "success"),
            ("line5", "learned"),
        ]
        self.assertEqual(len(app.filter_log_lines(entries, "all")), 5)
        self.assertEqual(len(app.filter_log_lines(entries, "info")), 3)
        self.assertEqual(len(app.filter_log_lines(entries, "error")), 1)

    def test_launcher_config_roundtrip_and_desktop_shortcut_linux(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = os.path.join(tmpdir, "launcher_config.json")
            self.assertEqual(app.load_launcher_config(cfg_path)["adb_port"], "5555")
            ok = app.save_launcher_config(
                {"adb_port": "5565", "use_vision": False, "vision_model": "llava:7b", "autoscroll": False},
                cfg_path,
            )
            self.assertTrue(ok)
            loaded = app.load_launcher_config(cfg_path)
            self.assertEqual(loaded["adb_port"], "5565")
            self.assertEqual(loaded["use_vision"], False)
            self.assertEqual(loaded["vision_model"], "llava:7b")
            self.assertEqual(loaded["autoscroll"], False)

            ok_sc, msg_sc = app.create_desktop_shortcut(desktop_dir=tmpdir)
            self.assertTrue(ok_sc, msg_sc)
            created = os.listdir(tmpdir)
            self.assertTrue(any(f.startswith("IK-Agent.") for f in created))

    def test_bot_green_bar_timer_detection_rejects_idle_castle_and_clears_stale(self):
        """Verifies bot.py only records timers on green progress lines and ignores idle Upgrade/Research costs."""
        extra_mods = {}
        for mod_name in ("cv2", "numpy", "ppadb", "ppadb.client", "rapidocr_onnxruntime", "psutil"):
            if mod_name not in sys.modules:
                try:
                    __import__(mod_name)
                except ImportError:
                    if mod_name == "ppadb.client":
                        extra_mods[mod_name] = types.SimpleNamespace(Client=object)
                    elif mod_name == "rapidocr_onnxruntime":
                        extra_mods[mod_name] = types.SimpleNamespace(RapidOCR=object)
                    elif mod_name == "psutil":
                        extra_mods[mod_name] = types.SimpleNamespace(pid_exists=lambda _pid: True)
                    else:
                        extra_mods[mod_name] = types.SimpleNamespace(ndarray=object)

        with mock.patch.dict(sys.modules, extra_mods):
            import bot
            import brain_lock

            # Build a compact 400x225 synthetic BGR frame (scales proportionally with screen_w/screen_h)
            w, h = 400, 225
            bg = (48, 56, 68)          # Dark slate UI background (BGR)
            blue_btn = (250, 190, 90)  # Sky-blue Upgrade/Research button (BGR)
            green_bar = (65, 210, 85)  # Vivid green progress bar ("green line") (BGR)
            white = (255, 255, 255)    # White countdown digits drawn over green bar

            frame = [[bg for _ in range(w)] for _ in range(h)]

            def paint_rect(x1, y1, x2, y2, color):
                for yy in range(max(0, y1), min(h, y2)):
                    row = frame[yy]
                    for xx in range(max(0, x1), min(w, x2)):
                        row[xx] = color

            # Row 1 (y~45): Idle Castle with static cost duration + blue Upgrade button (NO green bar)
            paint_rect(310, 35, 380, 56, blue_btn)
            # Tiny decorative 10x10 green icon near Castle row (must NOT trigger horizontal green bar)
            paint_rect(140, 40, 150, 50, green_bar)

            # Row 2 (y~105): Upgrading Academy with vivid green progress bar + white digits inside
            paint_rect(140, 102, 260, 114, green_bar)
            paint_rect(185, 105, 215, 111, white)  # Simulate white timer text splitting the green bar

            # Row 3 (y~160): Newly started Wall upgrade (15% green fill on left of bar, timer centered)
            paint_rect(140, 157, 175, 168, green_bar)

            # Row 4 (y~200): Idle Farm with blue Upgrade button
            paint_rect(310, 192, 380, 210, blue_btn)

            agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
            agent.screen_w = w
            agent.screen_h = h

            # Direct green-bar pixel checks
            self.assertFalse(agent.has_green_progress_bar(frame, 200, 45, w, h))   # Idle Castle
            self.assertFalse(agent.has_green_progress_bar(frame, 345, 45, w, h))   # Blue Upgrade button
            self.assertTrue(agent.has_green_progress_bar(frame, 200, 108, w, h))   # Upgrading Academy green line
            self.assertTrue(agent.has_green_progress_bar(frame, 200, 162, w, h))   # Newly started Wall left green fill
            self.assertFalse(agent.has_green_progress_bar(frame, 200, 200, w, h))  # Idle Farm

            ocr_items = [
                # Row 1: Castle idle (static cost 01:45:00 + Upgrade button)
                ("Castle Lv", "Castle Lv.10", 70, 42),
                ("", "01:45:00", 200, 45),
                ("Upgrade", "Upgrade", 345, 45),
                # Row 2: Academy actively upgrading (title slightly above green bar + white timer + Speed Up)
                ("Academy Lv", "Academy Lv.9", 75, 96),
                ("", "00:24:10", 200, 108),
                ("Speed Up", "Speed Up", 345, 105),
                # Row 3: Wall newly upgrading (short MM:SS timer on green line)
                ("Wall Lv", "Wall Lv.8", 65, 154),
                ("", "14:25", 200, 162),
                # Row 4: Farm idle (static cost 00:18:00 + Upgrade button)
                ("Farm Lv", "Farm Lv.7", 65, 198),
                ("", "00:18:00", 200, 200),
                ("Upgrade", "Upgrade", 345, 200),
            ]
            upgrade_buttons = [(345, 45), (345, 200)]

            active_timers, idle_buildings = agent.extract_row_timers(
                frame, ocr_items, upgrade_buttons=upgrade_buttons
            )
            self.assertNotIn("Castle", active_timers)
            self.assertNotIn("Farm", active_timers)
            self.assertEqual(active_timers.get("Academy"), 24 * 60 + 10)
            self.assertEqual(active_timers.get("Wall"), 14 * 60 + 25)
            self.assertIn("Castle", idle_buildings)
            self.assertIn("Farm", idle_buildings)
            self.assertNotIn("Academy", idle_buildings)
            self.assertNotIn("Wall", idle_buildings)

            # Academy Research screen check: blue Research button with cost 02:05:00 must be ignored
            research_ocr = [
                ("Research", "Research", 345, 42),
                ("", "02:05:00", 345, 48),
            ]
            self.assertEqual(
                agent.extract_active_screen_timers(
                    frame, research_ocr, idle_button_points=[(345, 45)], idle_keywords=("research",)
                ),
                [],
            )

            # Saving updates clears previously false Castle timer while storing real Academy & Wall timers
            with tempfile.TemporaryDirectory() as tmpdir:
                tmp_brain = os.path.join(tmpdir, "agent_brain.json")
                tmp_default = os.path.join(tmpdir, "agent_brain.default.json")
                tmp_lock = os.path.join(tmpdir, "agent_brain.json.lock")
                with mock.patch.object(brain_lock, "BRAIN_FILE", tmp_brain), mock.patch.object(
                    brain_lock, "DEFAULT_BRAIN_FILE", tmp_default
                ), mock.patch.object(brain_lock, "LOCK_FILE", tmp_lock):
                    brain_lock.save_brain(active_timers_update={"Castle": 6300})
                    updates = dict(active_timers)
                    for idle_b in idle_buildings:
                        if idle_b not in active_timers:
                            updates[idle_b] = 0
                    snap = brain_lock.save_brain(active_timers_update=updates)
                    self.assertNotIn("Castle", snap["active_timers"])
                    self.assertIn("Academy", snap["active_timers"])
                    self.assertIn("Wall", snap["active_timers"])

    def test_progress_rows_default_active_first_sorting_and_dynamic_numbering(self):
        """Active buildings AND active tasks float to #1, #2, #3... (soonest first), then idle items follow."""
        now = 20000.0
        brain = {
            "building_scores": {name: 5.0 for name in app.BUILDING_FIXED_ORDER},
            "task_scores": {name: 5.0 for name in app.TASK_FIXED_ORDER},
            "active_timers": {
                # Task finishing soonest -> must become #1!
                "Train Troops": {"started_at": now - 600, "ends_at": now + 300, "duration": 900},
                # Building finishing second -> must become #2!
                "Academy": {"started_at": now - 1000, "ends_at": now + 900, "duration": 1900},
                # Task finishing third -> must become #3!
                "Academy Research": {"started_at": now - 400, "ends_at": now + 1500, "duration": 1900},
            },
        }
        rows = app.build_progress_rows(brain, now=now)
        self.assertEqual([r["rank"] for r in rows], list(range(1, len(rows) + 1)))
        self.assertEqual([r["name"] for r in rows[:5]], ["Train Troops", "Academy", "Academy Research", "Castle", "Wall"])
        self.assertEqual(rows[0]["rank"], 1)
        self.assertEqual(rows[1]["rank"], 2)
        self.assertEqual(rows[2]["rank"], 3)
        self.assertEqual(rows[3]["rank"], 4)

        # When no timers are active, canonical order starts with #1 Castle .. #16 Alliance Help
        idle_rows = app.build_progress_rows(
            {"building_scores": brain["building_scores"], "task_scores": brain["task_scores"], "active_timers": {}},
            now=now,
        )
        self.assertEqual(idle_rows[0]["name"], "Castle")
        self.assertEqual(idle_rows[0]["rank"], 1)
        self.assertEqual(idle_rows[15]["name"], "Alliance Help")
        self.assertEqual(idle_rows[15]["rank"], 16)

    def _missing_runtime_module_stubs(self):
        class _StubChannel:
            def __init__(self, img, ch: int):
                self._img = img
                self._ch = ch

            def mean(self) -> float:
                h, w = self._img.shape[0], self._img.shape[1]
                total = h * w
                if total <= 0:
                    return 0.0
                if not self._img._rects:
                    return 0.0
                acc = 0.0
                for y1, y2, x1, x2, bgr in self._img._rects:
                    ry1, ry2 = max(0, y1), min(h, y2)
                    rx1, rx2 = max(0, x1), min(w, x2)
                    if ry2 > ry1 and rx2 > rx1:
                        acc += (ry2 - ry1) * (rx2 - rx1) * float(bgr[self._ch])
                return acc / float(total)

        class _StubRow:
            def __init__(self, img, y: int):
                self._img = img
                self._y = y

            def __len__(self) -> int:
                return self._img.shape[1]

            def __getitem__(self, x: int):
                for y1, y2, x1, x2, bgr in reversed(self._img._rects):
                    if y1 <= self._y < y2 and x1 <= x < x2:
                        return bgr
                return (0, 0, 0)

        class _StubImage:
            def __init__(self, shape, rects=None):
                self.shape = tuple(int(v) for v in shape)
                self.size = 1
                for v in self.shape:
                    self.size *= v
                self._rects = list(rects) if rects else []

            def __len__(self) -> int:
                return self.shape[0]

            def copy(self):
                return _StubImage(self.shape, self._rects)

            def __setitem__(self, key, val):
                if isinstance(key, tuple) and len(key) == 2:
                    ys, xs = key
                    y1 = 0 if ys.start is None else max(0, int(ys.start))
                    y2 = self.shape[0] if ys.stop is None else min(self.shape[0], int(ys.stop))
                    x1 = 0 if xs.start is None else max(0, int(xs.start))
                    x2 = self.shape[1] if xs.stop is None else min(self.shape[1], int(xs.stop))
                    if isinstance(val, (tuple, list)) and len(val) >= 3:
                        bgr = (int(val[0]), int(val[1]), int(val[2]))
                    else:
                        v = int(val)
                        bgr = (v, v, v)
                    if y2 > y1 and x2 > x1:
                        self._rects.append((y1, y2, x1, x2, bgr))

            def __getitem__(self, key):
                if isinstance(key, int):
                    return _StubRow(self, key)
                if isinstance(key, tuple) and len(key) == 2:
                    ys, xs = key
                    y1 = 0 if ys.start is None else max(0, int(ys.start))
                    y2 = self.shape[0] if ys.stop is None else min(self.shape[0], int(ys.stop))
                    x1 = 0 if xs.start is None else max(0, int(xs.start))
                    x2 = self.shape[1] if xs.stop is None else min(self.shape[1], int(xs.stop))
                    sub_rects = []
                    for ry1, ry2, rx1, rx2, bgr in self._rects:
                        oy1, oy2 = max(y1, ry1), min(y2, ry2)
                        ox1, ox2 = max(x1, rx1), min(x2, rx2)
                        if oy2 > oy1 and ox2 > ox1:
                            sub_rects.append((oy1 - y1, oy2 - y1, ox1 - x1, ox2 - x1, bgr))
                    c = self.shape[2] if len(self.shape) > 2 else 1
                    return _StubImage((max(0, y2 - y1), max(0, x2 - x1), c), sub_rects)
                if isinstance(key, tuple) and len(key) == 3:
                    return _StubChannel(self, int(key[2]))
                raise KeyError(key)

        def _stub_imread(path, _flag=1):
            try:
                with open(path, "rb") as fh:
                    hdr = fh.read(24)
                if len(hdr) >= 24 and hdr[:8] == b"\x89PNG\r\n\x1a\n":
                    w = int.from_bytes(hdr[16:20], "big")
                    h = int.from_bytes(hdr[20:24], "big")
                    return _StubImage((h, w, 3))
            except OSError:
                return None
            return None

        def _stub_imwrite(path, _img, *_args):
            with open(path, "wb") as fh:
                fh.write(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
            return True

        class _StubBytes(bytes):
            @property
            def size(self) -> int:
                return len(self)

        def _stub_fromfile(path, dtype=None):
            with open(path, "rb") as fh:
                return _StubBytes(fh.read())

        def _stub_imdecode(buf, flag=1):
            if isinstance(buf, (bytes, bytearray)) and len(buf) >= 24 and buf[:8] == b"\x89PNG\r\n\x1a\n":
                w = int.from_bytes(buf[16:20], "big")
                h = int.from_bytes(buf[20:24], "big")
                return _StubImage((h, w, 3))
            return buf

        def _stub_resize(img, sz, *_a, **_kw):
            if hasattr(img, "shape"):
                c = img.shape[2] if len(img.shape) > 2 else 1
                return _StubImage((int(sz[1]), int(sz[0]), c))
            return img

        extra_mods = {}
        for mod_name in ("cv2", "numpy", "ppadb", "ppadb.client", "rapidocr_onnxruntime", "psutil"):
            if mod_name not in sys.modules:
                try:
                    __import__(mod_name)
                except ImportError:
                    if mod_name == "ppadb.client":
                        extra_mods[mod_name] = types.SimpleNamespace(Client=object)
                    elif mod_name == "rapidocr_onnxruntime":
                        extra_mods[mod_name] = types.SimpleNamespace(RapidOCR=object)
                    elif mod_name == "psutil":
                        extra_mods[mod_name] = types.SimpleNamespace(pid_exists=lambda _pid: True)
                    elif mod_name == "numpy":
                        extra_mods[mod_name] = types.SimpleNamespace(
                            ndarray=_StubImage,
                            uint8=int,
                            int16=int,
                            frombuffer=lambda buf, dtype=None: _StubBytes(buf) if isinstance(buf, (bytes, bytearray)) else buf,
                            fromfile=_stub_fromfile,
                            zeros=lambda shape, dtype=None: _StubImage(shape),
                        )
                    elif mod_name == "cv2":
                        extra_mods[mod_name] = types.SimpleNamespace(
                            IMREAD_COLOR=1,
                            IMWRITE_JPEG_QUALITY=1,
                            FONT_HERSHEY_SIMPLEX=0,
                            LINE_AA=16,
                            MARKER_CROSS=0,
                            MARKER_DIAMOND=3,
                            TM_CCOEFF_NORMED=5,
                            COLOR_BGR2GRAY=6,
                            imdecode=_stub_imdecode,
                            imencode=lambda _ext, _img, *_a, **_kw: (True, b"\xff\xd8\xff\xd9"),
                            imread=_stub_imread,
                            imwrite=_stub_imwrite,
                            resize=_stub_resize,
                            cvtColor=lambda img, *_a, **_kw: img,
                            circle=lambda img, *_a, **_kw: img,
                            putText=lambda img, *_a, **_kw: img,
                            drawMarker=lambda img, *_a, **_kw: img,
                            rectangle=lambda img, *_a, **_kw: img,
                            matchTemplate=lambda _s, _t, _m=5: [[0.0]],
                            minMaxLoc=lambda _res: (0.0, 0.0, (0, 0), (0, 0)),
                        )
                    else:
                        extra_mods[mod_name] = types.SimpleNamespace()
        return extra_mods

    def test_brain_lock_vision_memory_and_task_delta_normalization(self):
        """Verifies vision_memory persistence/hit increments/capping and task_deltas alias normalization + clamping."""
        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import brain_lock

            with tempfile.TemporaryDirectory() as tmpdir:
                tmp_brain = os.path.join(tmpdir, "agent_brain.json")
                tmp_default = os.path.join(tmpdir, "agent_brain.default.json")
                tmp_lock = os.path.join(tmpdir, "agent_brain.json.lock")
                with mock.patch.object(brain_lock, "BRAIN_FILE", tmp_brain), mock.patch.object(
                    brain_lock, "DEFAULT_BRAIN_FILE", tmp_default
                ), mock.patch.object(brain_lock, "LOCK_FILE", tmp_lock):
                    # Task alias normalization + clamping to [-5.0, 10.0]
                    snap = brain_lock.save_brain(
                        task_deltas={"train": 5.0, "gnome": -20.0, "NotARealTask": 3.0}
                    )
                    self.assertEqual(snap["task_scores"]["Train Troops"], 10.0)
                    self.assertEqual(snap["task_scores"]["Gnome Hunting"], -5.0)
                    self.assertNotIn("NotARealTask", snap["task_scores"])
                    self.assertEqual(set(snap["task_scores"].keys()), set(brain_lock.TASK_WHITELIST))

                    # vision_memory persists, increments hits, rejects empty entries, and caps at MAX_VISION_MEMORY
                    snap1 = brain_lock.save_brain(
                        vision_memory_update={
                            "Event Banner | Claim": {
                                "screen_state": "Event Banner",
                                "button_text": "Close",
                                "x": 1820,
                                "y": 90,
                            },
                            "invalid_empty": {"screen_state": "Broken"},
                        }
                    )
                    self.assertIn("event banner | claim", snap1["vision_memory"])
                    self.assertEqual(snap1["vision_memory"]["event banner | claim"]["hits"], 1)
                    self.assertNotIn("invalid_empty", snap1["vision_memory"])

                    snap2 = brain_lock.save_brain(
                        vision_memory_update={
                            "event banner | claim": {
                                "screen_state": "Event Banner",
                                "button_text": "Close",
                                "x": 1820,
                                "y": 90,
                            }
                        }
                    )
                    self.assertEqual(snap2["vision_memory"]["event banner | claim"]["hits"], 2)

                    # Insert more than MAX_VISION_MEMORY items and verify strict cap
                    bulk = {
                        f"popup_sig_{i}": {"screen_state": f"Popup {i}", "button_text": "Dismiss", "x": 100, "y": 100}
                        for i in range(brain_lock.MAX_VISION_MEMORY + 8)
                    }
                    snap_cap = brain_lock.save_brain(vision_memory_update=bulk)
                    self.assertEqual(len(snap_cap["vision_memory"]), brain_lock.MAX_VISION_MEMORY)

    def test_bot_task_brain_planning_world_weighting_and_vision_memory(self):
        """Verifies bot.py reads task_scores for cycle order & world weighting and recalls/saves vision_memory."""
        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import bot
            import brain_lock

            with tempfile.TemporaryDirectory() as tmpdir:
                tmp_brain = os.path.join(tmpdir, "agent_brain.json")
                tmp_default = os.path.join(tmpdir, "agent_brain.default.json")
                tmp_lock = os.path.join(tmpdir, "agent_brain.json.lock")
                with mock.patch.object(brain_lock, "BRAIN_FILE", tmp_brain), mock.patch.object(
                    brain_lock, "DEFAULT_BRAIN_FILE", tmp_default
                ), mock.patch.object(brain_lock, "LOCK_FILE", tmp_lock):
                    agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
                    agent.screen_w = 1920
                    agent.screen_h = 1080
                    agent.brain = {
                        "building_scores": {"Castle": 6.0},
                        "task_scores": {
                            "Alliance Help": 4.0,
                            "Collect Troops": 9.5,
                            "Train Troops": 9.8,
                            "Academy Research": -4.0,  # Heavily penalized -> skipped when rng > 0.15
                            "Heal Wounded": 5.0,
                            "Resource Gathering": 2.0,
                            "Gnome Hunting": 10.0,
                        },
                        "vision_memory": {},
                    }

                    # World (10.0) > Military (9.8) > Buildings (6.0) > City Claims (4.0); Research (-4.0) skipped
                    plan = agent.get_task_execution_plan(rng_value=0.5)
                    self.assertEqual(plan, ["world", "military", "buildings", "city_claims"])
                    self.assertNotIn("research", plan)

                    # With exploration roll <= 0.15, research is still occasionally explored
                    explore_plan = agent.get_task_execution_plan(rng_value=0.1)
                    self.assertIn("research", explore_plan)

                    # World weighting strongly favors gnomes when Gnome Hunting (10.0) >> Resource Gathering (2.0)
                    self.assertEqual(agent.choose_world_activity(rng_value=0.80), "gnome")
                    agent.brain["task_scores"]["Gnome Hunting"] = 1.0
                    agent.brain["task_scores"]["Resource Gathering"] = 10.0
                    self.assertEqual(agent.choose_world_activity(rng_value=0.20), "resource")

                    # Vision recovery remembers popup fix in agent_brain.json and recalls it without calling Ollama
                    ocr_items = [
                        ("Spring Event", "Spring Event", 960, 120),
                        ("Limited Offer", "Limited Offer", 960, 220),
                        ("Skip Banner", "Skip Banner", 1700, 95),
                    ]
                    agent._remember_vision_recovery(
                        ocr_items,
                        {
                            "screen_state": "Spring Event Popup",
                            "button_text": "Skip Banner",
                            "scaled_x": 1700,
                            "scaled_y": 95,
                        },
                    )
                    reloaded = brain_lock.load_brain()
                    sig = agent._ocr_screen_signature(ocr_items)
                    self.assertIn(sig, reloaded["vision_memory"])
                    self.assertEqual(reloaded["vision_memory"][sig]["button_text"], "Skip Banner")

                    tapped = []
                    agent.tap_text_ocr = lambda items, targets, *_args: (tapped.append(targets) or True)
                    agent.tap_point = lambda x, y: tapped.append((x, y))
                    self.assertTrue(agent._try_vision_memory(ocr_items))
                    self.assertEqual(tapped[0], ["Skip Banner"])
                    self.assertEqual(brain_lock.load_brain()["vision_memory"][sig]["hits"], 2)

    def test_learn_from_video_apply_insight_writes_scores_and_learned_events(self):
        """Verifies learn_from_video writes building/task scores, extra buildings, and Progress Log learned_events."""
        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import brain_lock
            import learn_from_video

            with tempfile.TemporaryDirectory() as tmpdir:
                tmp_brain = os.path.join(tmpdir, "agent_brain.json")
                tmp_default = os.path.join(tmpdir, "agent_brain.default.json")
                tmp_lock = os.path.join(tmpdir, "agent_brain.json.lock")
                with mock.patch.object(brain_lock, "BRAIN_FILE", tmp_brain), mock.patch.object(
                    brain_lock, "DEFAULT_BRAIN_FILE", tmp_default
                ), mock.patch.object(brain_lock, "LOCK_FILE", tmp_lock):
                    # Core building + task
                    b1, t1, snap1 = learn_from_video.apply_video_insight(
                        {"building": "Hospital", "task": "Heal Wounded", "reason": "Healing troops"}
                    )
                    self.assertEqual(b1, "Hospital")
                    self.assertEqual(t1, "Heal Wounded")
                    self.assertEqual(snap1["building_scores"]["Hospital"], 8.0)  # 6.5 + 1.5
                    self.assertEqual(snap1["task_scores"]["Heal Wounded"], 9.0)  # 8.0 + 1.0
                    self.assertTrue(any(e["name"].startswith("Hospital") for e in snap1["learned_events"]))
                    self.assertTrue(any(e["name"].startswith("Heal Wounded") for e in snap1["learned_events"]))

                    # Distinct secondary building ('Gate Wall') must be recorded without polluting building_scores
                    b2, t2, snap2 = learn_from_video.apply_video_insight(
                        {"building": "Gate Wall", "task": None, "reason": "Upgrading outer gate"}
                    )
                    self.assertEqual(b2, "Gate Wall")
                    self.assertIsNone(t2)
                    self.assertNotIn("Gate Wall", snap2["building_scores"])
                    self.assertTrue(any(e["name"] == "Gate Wall" for e in snap2["learned_events"]))

                    # Junk insight is ignored cleanly
                    self.assertEqual(
                        learn_from_video.apply_video_insight({"building": "RandomNoise123", "task": "Bogus"}),
                        (None, None, None),
                    )

    def test_teach_agent_analyze_human_tap_writes_brain(self):
        """Verifies teach_agent records core building (+2.5), distinct Gate Wall, and task (+1.0) into brain."""
        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import brain_lock
            import game_state
            import teach_agent

            import numpy as _np

            class _FakeDevice:
                def shell(self, _cmd):
                    return f"mCurrentFocus=Window{{{teach_agent.GAME_PACKAGE}}}"

                def screencap(self):
                    return b"fake_png"

            fake_frame = _np.zeros((20, 20, 3), dtype=_np.uint8)

            def _box(cx, cy):
                return [[cx - 20, cy - 10], [cx + 20, cy - 10], [cx + 20, cy + 10], [cx - 20, cy + 10]]

            with tempfile.TemporaryDirectory() as tmpdir:
                tmp_brain = os.path.join(tmpdir, "agent_brain.json")
                tmp_default = os.path.join(tmpdir, "agent_brain.default.json")
                tmp_lock = os.path.join(tmpdir, "agent_brain.json.lock")
                tmp_db = os.path.join(tmpdir, "game_state.db")
                with mock.patch.object(brain_lock, "BRAIN_FILE", tmp_brain), mock.patch.object(
                    brain_lock, "DEFAULT_BRAIN_FILE", tmp_default
                ), mock.patch.object(brain_lock, "LOCK_FILE", tmp_lock), mock.patch.object(
                    game_state, "DATA_DIR", tmpdir
                ), mock.patch.object(
                    game_state, "DB_FILE", tmp_db
                ), mock.patch.object(
                    teach_agent, "capture_learned_knowledge_async"
                ):
                    dev = _FakeDevice()

                    # 1. Human taps Upgrade on Farm row -> Farm score +2.5 + learned_events
                    ocr_farm = [
                        (_box(300, 400), "Farm Lv.7", 0.95),
                        (_box(1500, 400), "Upgrade", 0.98),
                    ]
                    with mock.patch.object(teach_agent.cv2, "imdecode", return_value=fake_frame), mock.patch.object(
                        teach_agent, "_get_ocr", return_value=lambda _scr: (ocr_farm, None)
                    ):
                        teach_agent.analyze_human_tap(dev, 1500, 400, 1920, 1080)
                    b = brain_lock.load_brain()
                    self.assertEqual(b["building_scores"]["Farm"], 5.0)  # 2.5 + 2.5
                    self.assertTrue(any(e["name"].startswith("Farm") for e in b["learned_events"]))

                    # 2. Human taps Upgrade on distinct 'Gate Wall' -> logged in learned_events only
                    ocr_gate = [
                        (_box(300, 420), "Gate Wall", 0.95),
                        (_box(1500, 420), "Upgrade", 0.98),
                    ]
                    with mock.patch.object(teach_agent.cv2, "imdecode", return_value=fake_frame), mock.patch.object(
                        teach_agent, "_get_ocr", return_value=lambda _scr: (ocr_gate, None)
                    ):
                        teach_agent.analyze_human_tap(dev, 1500, 420, 1920, 1080)
                    b2 = brain_lock.load_brain()
                    self.assertNotIn("Gate Wall", b2["building_scores"])
                    self.assertTrue(any(e["name"] == "Gate Wall" for e in b2["learned_events"]))

                    # 3. Human taps Gnome Hunting button -> task_scores +1.0 + learned_events
                    ocr_task = [(_box(900, 600), "Gnome", 0.95)]
                    with mock.patch.object(teach_agent.cv2, "imdecode", return_value=fake_frame), mock.patch.object(
                        teach_agent, "_get_ocr", return_value=lambda _scr: (ocr_task, None)
                    ):
                        teach_agent.analyze_human_tap(dev, 905, 602, 1920, 1080)
                    b3 = brain_lock.load_brain()
                    self.assertEqual(b3["task_scores"]["Gnome Hunting"], 8.0)  # 7.0 + 1.0
                    self.assertTrue(any(e["name"].startswith("Gnome Hunting") for e in b3["learned_events"]))



    def test_bot_debug_snapshots_vlm_sanitization_and_prereq_propagation(self):
        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import bot
            import numpy as _np

            agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
            agent.screen_w = 1920
            agent.screen_h = 1080
            agent.template_cache = {}
            agent.debug = True

            # 1. VLM placeholder responses (like moondream echoing prompt hints) are rejected
            self.assertIsNone(
                agent._sanitize_vision_response(
                    {
                        "screen_state": "<short description>",
                        "action": "<tap|none>",
                        "x": None,
                        "y": None,
                        "button_text": "</text or null>",
                    }
                )
            )
            valid_v = agent._sanitize_vision_response(
                {"screen_state": "Event offer", "action": "tap", "x": 480, "y": 270, "button_text": "Close"}
            )
            self.assertIsNotNone(valid_v)
            self.assertEqual(valid_v["scaled_x"], 960)
            self.assertEqual(valid_v["scaled_y"], 540)

            # 2. Prerequisite-chain priority boost gives bounded boost when Castle requires Wall
            brain = {
                "building_scores": {"Castle": 10.0, "Wall": 8.5, "Farm": 2.5},
                "prerequisites": {"Castle": ["Wall"]},
            }
            self.assertEqual(agent.compute_effective_building_priority("Wall", brain), 9.0)
            self.assertEqual(agent.compute_effective_building_priority("Farm", brain), 2.5)

            # 3. Debug snapshot writer writes PNG + JSON and prunes beyond MAX_DEBUG_CAPTURES
            with tempfile.TemporaryDirectory() as tmpdir:
                frame = _np.zeros((1080, 1920, 3), dtype=_np.uint8)
                ocr_items = [("Castle", "Castle", 200, 200)]
                with mock.patch.object(bot, "DEBUG_DIR", tmpdir), mock.patch.object(
                    bot, "MAX_DEBUG_CAPTURES", 2
                ):
                    for i in range(3):
                        with mock.patch("time.strftime", return_value=f"20261214_12000{i}"):
                            saved = agent.save_debug_snapshot(
                                frame, ocr_items, reason="stuck_test", tap_point=(100, 100)
                            )
                        self.assertIsNotNone(saved)
                    pngs = [f for f in os.listdir(tmpdir) if f.endswith(".png")]
                    jsons = [f for f in os.listdir(tmpdir) if f.endswith(".json")]
                    self.assertLessEqual(len(pngs), 2)
                    self.assertLessEqual(len(jsons), 2)

    def test_brain_lock_vision_pruning_cooldown_clear_and_decay(self):
        extra_mods = {}
        if importlib.util.find_spec("psutil") is None:
            extra_mods["psutil"] = types.SimpleNamespace(pid_exists=lambda _pid: True)

        with mock.patch.dict(sys.modules, extra_mods):
            import brain_lock

            with tempfile.TemporaryDirectory() as tmpdir:
                tmp_brain = os.path.join(tmpdir, "agent_brain.json")
                tmp_default = os.path.join(tmpdir, "agent_brain.default.json")
                tmp_lock = os.path.join(tmpdir, "agent_brain.json.lock")
                with mock.patch.object(brain_lock, "BRAIN_FILE", tmp_brain), mock.patch.object(
                    brain_lock, "DEFAULT_BRAIN_FILE", tmp_default
                ), mock.patch.object(brain_lock, "LOCK_FILE", tmp_lock):
                    # Seed cooldown + vision memory + boosted score
                    snap1 = brain_lock.save_brain(
                        building_deltas={"Farm": 7.5},  # 2.5 -> 10.0
                        cooldowns_update={"Castle": time.time() + 1800},
                        vision_memory_update={
                            "promo | close": {"screen_state": "Promo", "button_text": "Close", "x": 100, "y": 100}
                        },
                        telemetry_deltas={"vision_recalls": 2},
                    )
                    self.assertIn("Castle", snap1["cooldowns"])
                    self.assertEqual(snap1["telemetry"]["vision_recalls"], 2)

                    # Clear cooldown (<= 0.0), fail vision memory 3 times -> pruned, apply decay
                    for _ in range(3):
                        snap1 = brain_lock.save_brain(
                            vision_memory_update={"promo | close": {"_outcome": "failure"}},
                            telemetry_deltas={"vision_failures": 1},
                        )
                    self.assertNotIn("promo | close", snap1["vision_memory"])
                    self.assertEqual(snap1["telemetry"]["vision_failures"], 3)

                    snap2 = brain_lock.save_brain(
                        stat_deltas={"cycles": 25},
                        cooldowns_update={"Castle": 0.0},
                        apply_decay=True,
                    )
                    self.assertNotIn("Castle", snap2["cooldowns"])
                    self.assertLess(snap2["building_scores"]["Farm"], 10.0)
                    self.assertEqual(snap2["telemetry"]["last_decay_cycle"], 25)

    def test_app_diagnostics_and_debug_mode_helpers(self):
        cmd_dbg = app.build_bot_command("/venv/python", True, "moondream", frozen=False, debug=True)
        self.assertIn("--debug", cmd_dbg)
        self.assertEqual(app.classify_log_line("[DEBUG] top match"), "system")
        self.assertEqual(app.classify_log_line("[DIAG] Templates: 17 PNGs checked"), "system")
        self.assertEqual(app.classify_log_line("[UNLOCKED] 'Wall' upgraded"), "success")

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = os.path.join(tmpdir, "launcher_config.json")
            app.save_launcher_config(
                {"adb_port": "5555", "use_vision": True, "vision_model": "moondream", "autoscroll": True, "debug_mode": True},
                cfg_path,
            )
            self.assertTrue(app.load_launcher_config(cfg_path)["debug_mode"])

        with mock.patch.object(
            app, "inspect_template_health", return_value={"total": 17, "oversized": ["research_menu.png (944x2583)"], "unreadable": [], "missing_dir": False}
        ), mock.patch.object(
            app, "load_brain_safe", return_value={"building_scores": {"Castle": 10.0}, "task_scores": {}, "active_timers": {}, "learned_events": [], "vision_memory": {}, "telemetry": {}}
        ), mock.patch.object(
            app, "try_auto_connect_adb", return_value="connected to 127.0.0.1:5555"
        ), mock.patch.object(
            app, "check_ollama_status", return_value=(True, "Ollama online · 'moondream' installed")
        ):
            diag = app.run_system_diagnostics("5555", "moondream")
        self.assertTrue(any("research_menu.png" in iss for iss in diag["issues"]))
        self.assertTrue(any("[DIAG] Brain OK:" in ln for ln in diag["lines"]))


    def _make_test_frame_and_cv2_patch(self, kc_mod):
        """Returns (frame, context_manager) working with real numpy/cv2 or minimal stubs."""
        import contextlib
        import numpy as _np

        if hasattr(_np, "zeros") and hasattr(kc_mod.cv2, "imwrite"):
            frame = _np.zeros((1080, 1920, 3), dtype=_np.uint8)
            frame[200:460, 400:1620] = (40, 180, 90)
            return frame, contextlib.nullcontext()

        class _FakeFrame:
            def __init__(self, shape=(1080, 1920, 3)):
                self.shape = shape
                self.size = shape[0] * shape[1] * shape[2]

            def __getitem__(self, key):
                return _FakeFrame((120, 220, 3))

            def copy(self):
                return _FakeFrame(self.shape)

        def _fake_imwrite(path, _img, _params=None):
            with open(path, "wb") as fh:
                fh.write(b"\x89PNG\r\n\x1a\nFAKE")
            return True

        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(kc_mod.cv2, "imwrite", _fake_imwrite, create=True))
        stack.enter_context(mock.patch.object(kc_mod.cv2, "resize", lambda img, sz: img, create=True))
        stack.enter_context(mock.patch.object(kc_mod.cv2, "rectangle", lambda *a, **kw: None, create=True))
        stack.enter_context(mock.patch.object(kc_mod.cv2, "putText", lambda *a, **kw: None, create=True))
        stack.enter_context(mock.patch.object(kc_mod.cv2, "FONT_HERSHEY_SIMPLEX", 0, create=True))
        stack.enter_context(mock.patch.object(kc_mod.cv2, "LINE_AA", 16, create=True))
        stack.enter_context(mock.patch.object(kc_mod.cv2, "IMWRITE_JPEG_QUALITY", 1, create=True))
        return _FakeFrame(), stack

    def test_knowledge_capture_local_crop_store_and_legacy_index_cleanup(self):
        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import knowledge_capture as kc

            kc.reset_capture_state()
            frame, cv_ctx = self._make_test_frame_and_cv2_patch(kc)

            with cv_ctx, tempfile.TemporaryDirectory() as tmpdir:
                pdir = os.path.join(tmpdir, "photos")
                kdir = os.path.join(tmpdir, "knowledge_base")
                idx_file = os.path.join(kdir, "knowledge_index.json")
                with mock.patch.object(kc, "DATA_DIR", tmpdir), mock.patch.object(
                    kc, "PHOTOS_DIR", pdir
                ), mock.patch.object(kc, "KNOWLEDGE_DIR", kdir), mock.patch.object(
                    kc, "INDEX_FILE", idx_file
                ):
                    # 1. Capture crop + compressed screenshot into photos/YYYY-MM-DD/
                    fake_ollama = {"crop_box": (1400, 340, 1620, 460), "summary": "Castle Upgrade button"}
                    with mock.patch.object(kc, "ask_ollama_knowledge_crop", return_value=fake_ollama):
                        entry = kc.capture_learned_knowledge(
                            frame,
                            label="Castle",
                            kind="building",
                            note="Upgrade verified (+1.5)",
                            source="bot",
                            use_vision=True,
                        )
                    self.assertIsNotNone(entry)
                    self.assertEqual(entry["vision_summary"], "Castle Upgrade button")
                    self.assertEqual(entry["reason"], "learned-building")
                    self.assertTrue(os.path.exists(entry["photo_path"]))
                    self.assertTrue(os.path.exists(entry["crop_path"]))
                    self.assertRegex(
                        os.path.basename(entry["photo_path"]),
                        r"^\d{2}-\d{2}-\d{2}_learned-building\.jpg$",
                    )
                    self.assertRegex(
                        os.path.basename(entry["crop_path"]),
                        r"^\d{2}-\d{2}-\d{2}_learned-building-crop\.jpg$",
                    )
                    self.assertNotIn("synced_to_github", entry)
                    self.assertEqual(kc.get_knowledge_stats(), {"total": 1})

                    # 2. Legacy sync fields on old index entries are ignored on load
                    with open(idx_file, "w", encoding="utf-8") as fh:
                        json.dump(
                            [
                                {
                                    "id": "legacy_1",
                                    "name": "Wall",
                                    "synced_to_github": True,
                                    "github_repo": "owner/repo",
                                    "github_branch": "knowledge",
                                }
                            ],
                            fh,
                        )
                    loaded = kc.load_knowledge_index()
                    self.assertEqual(len(loaded), 1)
                    self.assertEqual(loaded[0]["name"], "Wall")
                    for old_field in ("synced_to_github", "github_repo", "github_branch"):
                        self.assertNotIn(old_field, loaded[0])

        self.assertEqual(app.classify_log_line("[KNOWLEDGE] Saved photo 2026-12-14/12-00-00_learned-building.jpg"), "success")

    def test_local_crop_capture_works_with_no_settings(self):
        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import knowledge_capture as kc

            self.assertFalse(hasattr(kc, "read_knowledge_prefs"))
            kc.reset_capture_state()
            frame, cv_ctx = self._make_test_frame_and_cv2_patch(kc)

            with cv_ctx, tempfile.TemporaryDirectory() as tmpdir:
                # Deliberately create NO launcher_config.json at all
                self.assertFalse(os.path.exists(os.path.join(tmpdir, "launcher_config.json")))

                pdir = os.path.join(tmpdir, "photos")
                kdir = os.path.join(tmpdir, "knowledge_base")
                idx_file = os.path.join(kdir, "knowledge_index.json")
                with mock.patch.object(kc, "DATA_DIR", tmpdir), mock.patch.object(
                    kc, "PHOTOS_DIR", pdir
                ), mock.patch.object(kc, "KNOWLEDGE_DIR", kdir), mock.patch.object(
                    kc, "INDEX_FILE", idx_file
                ), mock.patch(
                    "urllib.request.urlopen",
                    side_effect=AssertionError("Network call must not happen during local photo capture"),
                ):
                    evt_entry = kc.capture_event_photo(frame, reason="new-screen", label="City")
                    self.assertIsNotNone(evt_entry)
                    self.assertTrue(os.path.exists(evt_entry["photo_path"]))
                    self.assertTrue(evt_entry["photo_path"].startswith(pdir))

                    entry = kc.capture_learned_knowledge(
                        frame,
                        label="Academy",
                        kind="building",
                        note="Local crop only",
                        source="bot",
                        tap_point=(500, 260),
                    )
                    self.assertIsNotNone(entry)
                    self.assertTrue(os.path.exists(entry["photo_path"]))
                    self.assertTrue(os.path.exists(entry["crop_path"]))
                    self.assertTrue(entry["photo_path"].startswith(pdir))
                    self.assertEqual(kc.get_knowledge_stats(), {"total": 2})
                    indexed = kc.load_knowledge_index()
                    self.assertEqual(len(indexed), 2)
                    self.assertNotIn("synced_to_github", indexed[0])
                    self.assertNotIn("synced_to_github", indexed[1])


    def test_test_agent_audits_and_live_probe(self):
        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import test_agent as ta
            import cv2 as _cv2
            import numpy as _np

            with mock.patch.object(ta, "cv2", ta.cv2 or _cv2), mock.patch.object(ta, "np", ta.np or _np):
                tpl_rep = ta.audit_templates()
                self.assertGreaterEqual(tpl_rep["total"], 15)
                self.assertEqual(tpl_rep["missing_refs"], [])

                brain_rep = ta.audit_brain_integrity()
                self.assertTrue(brain_rep["ok"])

                class _FakeProbeDev:
                    serial = "127.0.0.1:5555"

                    def shell(self, cmd):
                        if "wm size" in cmd:
                            return "Physical size: 1920x1080"
                        return "mCurrentFocus=Window{com.gtarcade.ioe.global}"

                    def screencap(self):
                        return b"fake_png"

                frame = _np.zeros((1080, 1920, 3), dtype=_np.uint8)
                frame[392:408, 600:950] = (0, 220, 0)  # Green progress line
                ocr_box = [[580, 388], [720, 388], [720, 412], [580, 412]]
                b_box = [[180, 388], [320, 388], [320, 412], [180, 412]]
                fake_ocr = lambda _scr: ([(b_box, "Castle", 0.96), (ocr_box, "00:12:30", 0.95)], None)

                with tempfile.TemporaryDirectory() as tmpdir:
                    with mock.patch.object(ta.cv2, "imdecode", return_value=frame):
                        probe = ta.run_live_screen_probe(
                            save_overlay=True,
                            device=_FakeProbeDev(),
                            ocr=fake_ocr,
                            out_dir=tmpdir,
                        )
                    self.assertTrue(probe["ok"])
                    self.assertTrue(probe["in_foreground"])
                    self.assertIn("Castle", probe["detected_buildings"])
                    self.assertIn(750, probe["green_timers_sec"])
                    self.assertTrue(os.path.exists(probe["overlay_path"]))

        self.assertEqual(app.classify_log_line("[TESTER] Brain (PASS): 15 buildings"), "success")
        self.assertEqual(app.classify_log_line("[TESTER] Brain (FAIL): bad score"), "error")
        with mock.patch("runpy.run_path") as mock_run_path:
            self.assertTrue(app.dispatch_worker_mode(["--worker-test-agent", "--mode", "dry"]))
            mock_run_path.assert_called_once_with(app.TEST_AGENT_SCRIPT, run_name="__main__")


    def test_auto_photo_capture_works_with_no_settings(self):
        """Capture is always ON in bot.py and teach_agent.py with no launcher_config.json at all."""
        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import bot
            import brain_lock
            import knowledge_capture as kc
            import teach_agent

            self.assertFalse(hasattr(kc, "read_knowledge_prefs"))
            kc.reset_capture_state()
            frame, cv_ctx = self._make_test_frame_and_cv2_patch(kc)
            with cv_ctx, tempfile.TemporaryDirectory() as tmpdir:
                self.assertFalse(os.path.exists(os.path.join(tmpdir, "launcher_config.json")))

                agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
                agent.screen_w = 1920
                agent.screen_h = 1080
                agent.vision_model = "moondream"
                agent.use_vision = True
                agent.debug = False
                agent.template_cache = {}
                agent.brain = {
                    "building_scores": {"Castle": 10.0, "Wall": 8.5},
                    "task_scores": {"Alliance Help": 10.0},
                    "prerequisites": {},
                    "cooldowns": {},
                    "active_timers": {},
                    "learned_events": [],
                    "vision_memory": {},
                }
                vision_reply = {
                    "screen_state": "Promo Popup",
                    "action": "tap",
                    "button_text": "Dismiss",
                    "scaled_x": 1500,
                    "scaled_y": 200,
                }
                ocr_items = [("Promo Popup", "Promo Popup", 960, 200), ("Dismiss", "Dismiss", 1500, 200)]

                tmp_brain = os.path.join(tmpdir, "agent_brain.json")
                tmp_default = os.path.join(tmpdir, "agent_brain.default.json")
                tmp_lock = os.path.join(tmpdir, "agent_brain.json.lock")
                with mock.patch.object(brain_lock, "BRAIN_FILE", tmp_brain), mock.patch.object(
                    brain_lock, "DEFAULT_BRAIN_FILE", tmp_default
                ), mock.patch.object(brain_lock, "LOCK_FILE", tmp_lock), mock.patch.object(
                    kc, "DATA_DIR", tmpdir
                ), mock.patch.object(
                    agent, "capture_state", return_value=(frame, ocr_items)
                ), mock.patch.object(
                    agent, "find_and_tap", return_value=False
                ), mock.patch.object(
                    agent, "get_top_template_matches", return_value=[]
                ), mock.patch.object(
                    agent, "_try_vision_memory", return_value=None
                ), mock.patch.object(
                    agent, "ask_ollama_vision", return_value=vision_reply
                ), mock.patch.object(
                    agent, "tap_text_ocr", side_effect=lambda _ocr, words, *_a: "Dismiss" in words
                ), mock.patch.object(
                    bot, "capture_event_photo_async"
                ) as mock_event_cap, mock.patch.object(
                    bot, "capture_learned_knowledge_async"
                ) as mock_learned_cap, mock.patch("time.sleep"):
                    agent.recover_to_city()
                    mock_event_cap.assert_called()
                    self.assertEqual(mock_event_cap.call_args.kwargs.get("reason"), "unknown-screen")
                    mock_learned_cap.assert_called()
                    self.assertEqual(mock_learned_cap.call_args.kwargs.get("reason"), "learned-button")
                    self.assertFalse(mock_learned_cap.call_args.kwargs.get("use_vision"))

                # First-seen screen & building capture fires ONLY once per unique name
                seen_file = os.path.join(tmpdir, "knowledge_base", "seen_entities.json")
                with mock.patch.object(kc, "SEEN_FILE", seen_file), mock.patch.object(
                    bot, "capture_event_photo_async"
                ) as mock_evt_seen, mock.patch.object(
                    bot, "capture_learned_knowledge_async"
                ) as mock_bld_seen:
                    self.assertTrue(agent._capture_first_seen_screen(frame, "city", ocr_items))
                    self.assertFalse(agent._capture_first_seen_screen(frame, "city", ocr_items))
                    self.assertEqual(mock_evt_seen.call_count, 1)
                    self.assertEqual(mock_evt_seen.call_args.kwargs.get("reason"), "new-screen")

                    self.assertTrue(agent._capture_first_seen_building(frame, "Castle", (500, 400), ocr_items))
                    self.assertFalse(agent._capture_first_seen_building(frame, "Castle", (500, 400), ocr_items))
                    self.assertEqual(mock_bld_seen.call_count, 1)
                    self.assertEqual(mock_bld_seen.call_args.kwargs.get("reason"), "learned-building")
                    self.assertTrue(mock_bld_seen.call_args.kwargs.get("save_crop"))

                # teach_agent.analyze_human_tap captures crop + full screenshot with no settings file
                class _FakeDev:
                    def shell(self, _cmd):
                        return teach_agent.GAME_PACKAGE

                    def screencap(self):
                        return b"fake_png"

                ocr_building = [
                    ([[150, 380], [320, 380], [320, 420], [150, 420]], "Castle", 0.96),
                    ([[1500, 380], [1640, 380], [1640, 420], [1500, 420]], "Upgrade", 0.96),
                ]
                ocr_task = [
                    ([[800, 500], [980, 500], [980, 540], [800, 540]], "Train Troops", 0.95),
                ]
                with mock.patch.object(brain_lock, "BRAIN_FILE", tmp_brain), mock.patch.object(
                    brain_lock, "DEFAULT_BRAIN_FILE", tmp_default
                ), mock.patch.object(brain_lock, "LOCK_FILE", tmp_lock), mock.patch.object(
                    teach_agent.np, "frombuffer", lambda b, dt: b, create=True
                ), mock.patch.object(
                    teach_agent.np, "uint8", int, create=True
                ), mock.patch.object(
                    teach_agent.cv2, "imdecode", lambda _a, _m: frame, create=True
                ), mock.patch.object(
                    teach_agent.cv2, "IMREAD_COLOR", 1, create=True
                ), mock.patch.object(
                    teach_agent, "_record_human_shadow_telemetry"
                ), mock.patch.object(
                    teach_agent, "capture_learned_knowledge_async"
                ) as mock_ta_cap:
                    with mock.patch.object(teach_agent, "_get_ocr", return_value=lambda _s: (ocr_building, None)):
                        teach_agent.analyze_human_tap(_FakeDev(), 1570, 400, 1920, 1080)
                    self.assertEqual(mock_ta_cap.call_count, 1)
                    self.assertEqual(mock_ta_cap.call_args.kwargs.get("reason"), "learned-building")
                    self.assertTrue(mock_ta_cap.call_args.kwargs.get("save_crop"))
                    self.assertFalse(mock_ta_cap.call_args.kwargs.get("use_vision"))

                    with mock.patch.object(teach_agent, "_get_ocr", return_value=lambda _s: (ocr_task, None)):
                        teach_agent.analyze_human_tap(_FakeDev(), 890, 520, 1920, 1080)
                    self.assertEqual(mock_ta_cap.call_count, 2)
                    self.assertEqual(mock_ta_cap.call_args.kwargs.get("reason"), "learned-button")
                    self.assertTrue(mock_ta_cap.call_args.kwargs.get("save_crop"))
                    self.assertFalse(mock_ta_cap.call_args.kwargs.get("use_vision"))

    def test_auto_photos_naming_format_50_day_cap_dup_guard_no_delete_and_size_warn(self):
        """Tests folder creation, HH-MM-SS_<reason>.jpg naming, 960x540 q70, 50/day cap, 60s aHash dedup, zero deletions, 5GB warning, and error resilience."""
        import logging

        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import knowledge_capture as kc

            kc.reset_capture_state()

            class _PatternFrame:
                def __init__(self, pattern_id: int, shape=(1080, 1920, 3)):
                    self.shape = shape
                    self.size = shape[0] * shape[1] * shape[2]
                    self.pattern_id = pattern_id
                    # Build an 8x8 deterministic pixel grid with genuinely distinct aHash per pattern_id
                    self.pixels = [
                        [
                            (240, 240, 240) if (((r * 8 + c + pattern_id * 7) ^ (pattern_id * 13)) & (1 << ((r + pattern_id) % 5))) else (20, 20, 20)
                            for c in range(8)
                        ]
                        for r in range(8)
                    ]

                def __getitem__(self, key):
                    return _PatternFrame(self.pattern_id, (180, 260, 3))

                def copy(self):
                    return _PatternFrame(self.pattern_id, self.shape)

            written_calls: list[tuple[str, tuple[int, ...], list[int] | None]] = []
            resize_calls: list[tuple[int, int]] = []

            def _rec_resize(img, sz):
                resize_calls.append((int(sz[0]), int(sz[1])))
                out = _PatternFrame(getattr(img, "pattern_id", 0), (int(sz[1]), int(sz[0]), 3))
                out.pixels = getattr(img, "pixels", out.pixels)
                return out

            def _rec_imwrite(path, img, params=None):
                written_calls.append((path, getattr(img, "shape", ()), list(params) if params else None))
                with open(path, "wb") as fh:
                    fh.write(b"\xff\xd8\xff\xe0FAKEJPEG" + b"0" * 64)
                return True

            with tempfile.TemporaryDirectory() as tmpdir:
                pdir = os.path.join(tmpdir, "photos")
                kdir = os.path.join(tmpdir, "knowledge_base")
                idx_file = os.path.join(kdir, "knowledge_index.json")

                with mock.patch.object(kc, "DATA_DIR", tmpdir), mock.patch.object(
                    kc, "PHOTOS_DIR", pdir
                ), mock.patch.object(kc, "KNOWLEDGE_DIR", kdir), mock.patch.object(
                    kc, "INDEX_FILE", idx_file
                ), mock.patch.object(
                    kc.cv2, "resize", _rec_resize, create=True
                ), mock.patch.object(
                    kc.cv2, "imwrite", _rec_imwrite, create=True
                ), mock.patch.object(
                    kc.cv2, "IMWRITE_JPEG_QUALITY", 1, create=True
                ), mock.patch(
                    "urllib.request.urlopen",
                    side_effect=AssertionError("No network or GitHub calls allowed"),
                ), mock.patch(
                    "os.remove",
                    side_effect=AssertionError("Must NEVER delete any photo"),
                ), mock.patch(
                    "os.unlink",
                    side_effect=AssertionError("Must NEVER unlink any photo"),
                ), mock.patch(
                    "shutil.rmtree",
                    side_effect=AssertionError("Must NEVER rmtree photos"),
                ):
                    # 1. File naming, daily YYYY-MM-DD folder creation, 960x540 resize, JPEG q70
                    day1_ts = time.mktime((2026, 12, 14, 10, 15, 30, 0, 0, -1))
                    e1 = kc.capture_event_photo(
                        _PatternFrame(1),
                        reason="upgrade-failed",
                        label="Castle",
                        kind="building",
                        note="Upgrade no_effect",
                        tap_point=(500, 400),
                        save_crop=True,
                        now=day1_ts,
                    )
                    self.assertIsNotNone(e1)
                    expected_day1 = os.path.join(pdir, "2026-12-14")
                    self.assertTrue(os.path.isdir(expected_day1))
                    self.assertEqual(os.path.dirname(e1["photo_path"]), expected_day1)
                    self.assertEqual(os.path.basename(e1["photo_path"]), "10-15-30_upgrade-failed.jpg")
                    self.assertEqual(os.path.basename(e1["crop_path"]), "10-15-30_upgrade-failed-crop.jpg")
                    self.assertIn((960, 540), resize_calls)
                    self.assertEqual(written_calls[0][2], [1, 70])
                    self.assertEqual(written_calls[1][2], [1, 70])

                    # 2. Duplicate guard: identical / near-identical image within 60s is skipped
                    dup_same = kc.capture_event_photo(
                        _PatternFrame(1),
                        reason="unknown-screen",
                        now=day1_ts + 25.0,
                    )
                    self.assertIsNone(dup_same)

                    near_same = _PatternFrame(1)
                    near_same.pixels[0][0] = (235, 235, 235)  # Tiny change -> same aHash
                    self.assertIsNone(
                        kc.capture_event_photo(near_same, reason="unknown-screen", now=day1_ts + 45.0)
                    )

                    # Distinct image within 60s IS saved
                    distinct_frame = _PatternFrame(2)
                    # Invert pattern 1 so Hamming distance is maximized (64 bits!)
                    distinct_frame.pixels = [
                        [(20, 20, 20) if px[0] > 128 else (240, 240, 240) for px in row]
                        for row in _PatternFrame(1).pixels
                    ]
                    e2 = kc.capture_event_photo(
                        distinct_frame,
                        reason="prerequisite-popup",
                        now=day1_ts + 50.0,
                    )
                    self.assertIsNotNone(e2)
                    self.assertEqual(os.path.basename(e2["photo_path"]), "10-16-20_prerequisite-popup.jpg")

                    # Same image AFTER 60s window IS saved again
                    e3 = kc.capture_event_photo(
                        distinct_frame,
                        reason="new-screen",
                        now=day1_ts + 115.0,
                    )
                    self.assertIsNotNone(e3)
                    self.assertEqual(os.path.basename(e3["photo_path"]), "10-17-25_new-screen.jpg")

                    # 3. 50 photos/day cap: fill up to 50 files in today's folder; 51st is skipped
                    already = kc.count_photos_in_dir(expected_day1)
                    self.assertEqual(already, 4)  # e1 full + e1 crop + e2 + e3
                    t_cursor = day1_ts + 200.0
                    for i in range(50 - already):
                        t_cursor += 65.0  # outside 60s dedup window
                        res = kc.capture_event_photo(
                            _PatternFrame(i + 10),
                            reason="unknown-screen",
                            now=t_cursor,
                        )
                        self.assertIsNotNone(res)
                    self.assertEqual(kc.count_photos_in_dir(expected_day1), 50)

                    # 51st photo on same day MUST be skipped
                    over_cap = kc.capture_event_photo(
                        _PatternFrame(999),
                        reason="new-screen",
                        now=t_cursor + 120.0,
                    )
                    self.assertIsNone(over_cap)
                    self.assertEqual(kc.count_photos_in_dir(expected_day1), 50)

                    # Next day rolls over cleanly into a new YYYY-MM-DD folder
                    day2_ts = day1_ts + 86400.0
                    e_day2 = kc.capture_event_photo(
                        _PatternFrame(777),
                        reason="learned-button",
                        now=day2_ts,
                    )
                    self.assertIsNotNone(e_day2)
                    self.assertEqual(os.path.dirname(e_day2["photo_path"]), os.path.join(pdir, "2026-12-15"))

                    # 4. Startup >5 GB folder warning logs ONE WARNING line without deleting anything
                    warn_records: list[str] = []

                    class _CapHandler(logging.Handler):
                        def emit(self, record):
                            if record.levelno == logging.WARNING:
                                warn_records.append(record.getMessage())

                    test_log = logging.getLogger("IKPhotosWarnTest")
                    test_log.setLevel(logging.DEBUG)
                    test_log.propagate = False
                    handler = _CapHandler()
                    test_log.addHandler(handler)
                    try:
                        # Under limit -> no warning
                        total_sz = kc.get_photos_folder_size_bytes(pdir)
                        self.assertGreater(total_sz, 0)
                        self.assertIsNone(
                            kc.check_photos_folder_size_warning(test_log, photos_dir=pdir, limit_bytes=total_sz + 1024)
                        )
                        self.assertEqual(len(warn_records), 0)

                        # Over limit -> exactly ONE warning, zero deletions
                        msg = kc.check_photos_folder_size_warning(test_log, photos_dir=pdir, limit_bytes=total_sz - 1)
                        self.assertIsNotNone(msg)
                        self.assertEqual(len(warn_records), 1)
                        self.assertIn("never auto-deleted", warn_records[0])
                        self.assertEqual(kc.count_photos_in_dir(expected_day1), 50)
                    finally:
                        test_log.removeHandler(handler)

                    # 5. Failure resilience: imwrite crash is swallowed & logged at DEBUG
                    with mock.patch.object(kc.cv2, "imwrite", side_effect=OSError("disk full"), create=True):
                        self.assertIsNone(
                            kc.capture_event_photo(_PatternFrame(888), reason="unknown-screen", now=day2_ts + 120.0)
                        )

    def test_bot_check_buildings_captures_upgrade_failed_and_prerequisite_popup(self):
        """Verifies bot.check_buildings triggers upgrade-failed on no_effect and prerequisite-popup on blocked_popup."""
        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import bot
            import brain_lock
            import knowledge_capture as kc

            kc.reset_capture_state()
            frame, cv_ctx = self._make_test_frame_and_cv2_patch(kc)

            with cv_ctx, tempfile.TemporaryDirectory() as tmpdir:
                tmp_brain = os.path.join(tmpdir, "agent_brain.json")
                tmp_default = os.path.join(tmpdir, "agent_brain.default.json")
                tmp_lock = os.path.join(tmpdir, "agent_brain.json.lock")
                seen_file = os.path.join(tmpdir, "knowledge_base", "seen_entities.json")

                agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
                agent.screen_w = 1920
                agent.screen_h = 1080
                agent.vision_model = "moondream"
                agent.use_vision = False
                agent.debug = False
                agent.template_cache = {}
                agent.brain = {
                    "building_scores": {"Castle": 10.0, "Wall": 8.0},
                    "task_scores": {},
                    "prerequisites": {},
                    "cooldowns": {},
                    "active_timers": {},
                    "learned_events": [],
                    "vision_memory": {},
                }

                # Case A: blocked_popup -> prerequisite-popup capture (even if OCR finds 0 prereq names)
                ocr_castle = [("Castle", "Castle", 260, 400)]
                ocr_popup = [("Upgrade Condition", "Upgrade Condition", 960, 260)]
                with mock.patch.object(brain_lock, "BRAIN_FILE", tmp_brain), mock.patch.object(
                    brain_lock, "DEFAULT_BRAIN_FILE", tmp_default
                ), mock.patch.object(brain_lock, "LOCK_FILE", tmp_lock), mock.patch.object(
                    kc, "SEEN_FILE", seen_file
                ), mock.patch.object(
                    agent, "find_and_tap", side_effect=[True, False, False, False]
                ), mock.patch.object(
                    agent, "capture_state", return_value=(frame, ocr_castle)
                ), mock.patch.object(
                    agent, "find_all_matches", side_effect=[[(1600, 400)], [], [], [], []]
                ), mock.patch.object(
                    agent, "extract_row_timers", return_value=({}, set())
                ), mock.patch.object(
                    agent, "extract_active_screen_timers", return_value=[]
                ), mock.patch.object(
                    agent, "tap_point"
                ), mock.patch.object(
                    agent, "_telemetry_log_action", return_value=1
                ), mock.patch.object(
                    agent, "_telemetry_log_outcome"
                ), mock.patch.object(
                    agent, "_evaluate_upgrade_tap", return_value=("blocked_popup", frame, ocr_popup)
                ), mock.patch.object(
                    agent, "swipe_down_list"
                ), mock.patch.object(
                    bot, "capture_learned_knowledge_async"
                ) as mock_learned, mock.patch.object(
                    bot, "capture_event_photo_async"
                ) as mock_event, mock.patch("time.sleep"):
                    agent.check_buildings(frame)
                    reasons_learned = [c.kwargs.get("reason") for c in mock_learned.call_args_list]
                    self.assertIn("prerequisite-popup", reasons_learned)
                    self.assertIn("learned-building", reasons_learned)
                    reasons_event = [c.kwargs.get("reason") for c in mock_event.call_args_list]
                    self.assertIn("new-screen", reasons_event)

                # Case B: no_effect -> upgrade-failed capture
                with mock.patch.object(brain_lock, "BRAIN_FILE", tmp_brain), mock.patch.object(
                    brain_lock, "DEFAULT_BRAIN_FILE", tmp_default
                ), mock.patch.object(brain_lock, "LOCK_FILE", tmp_lock), mock.patch.object(
                    kc, "SEEN_FILE", seen_file
                ), mock.patch.object(
                    agent, "find_and_tap", side_effect=[True, False, False]
                ), mock.patch.object(
                    agent, "capture_state", return_value=(frame, [("Wall", "Wall", 260, 400)])
                ), mock.patch.object(
                    agent, "find_all_matches", side_effect=[[(1600, 400)], [], [], [], []]
                ), mock.patch.object(
                    agent, "extract_row_timers", return_value=({}, set())
                ), mock.patch.object(
                    agent, "extract_active_screen_timers", return_value=[]
                ), mock.patch.object(
                    agent, "tap_point"
                ), mock.patch.object(
                    agent, "_telemetry_log_action", return_value=2
                ), mock.patch.object(
                    agent, "_telemetry_log_outcome"
                ), mock.patch.object(
                    agent, "_evaluate_upgrade_tap", return_value=("no_effect", frame, [("Wall", "Wall", 260, 400)])
                ), mock.patch.object(
                    agent, "swipe_down_list"
                ), mock.patch.object(
                    bot, "capture_event_photo_async"
                ) as mock_event2, mock.patch.object(
                    bot, "capture_learned_knowledge_async"
                ), mock.patch("time.sleep"):
                    agent.check_buildings(frame)
                    reasons_event2 = [c.kwargs.get("reason") for c in mock_event2.call_args_list]
                    self.assertIn("upgrade-failed", reasons_event2)
                    # builder_menu was already seen in Case A -> NOT re-captured!
                    self.assertNotIn("new-screen", reasons_event2)

    def test_evaluate_upgrade_tap_prioritizes_verified_and_popup_region(self):
        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import bot
            import numpy as _np

            agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
            agent.screen_w = 1920
            agent.screen_h = 1080
            agent.template_cache = {}
            frame = _np.zeros((1080, 1920, 3), dtype=_np.uint8)
            frame[410:426, 620:960] = (0, 220, 0)  # Green progress line

            before_ocr = [("Castle", "Castle", 300, 400)]
            before_btns = [(1700, 400)]
            # Case 1: Active HH:MM:SS timer + disappeared Upgrade button MUST return 'verified'
            # even if close_btn matches on screen and 'Speedups' text sits outside popup_modal (x=1710 > 0.85*1920)
            after_ocr_ver = [
                ("Castle", "Castle", 300, 400),
                ("", "00:45:00", 740, 418),
                ("Speedups", "Speedups", 1710, 400),
                ("Temporary Builders Left", "Temporary Builders Left", 180, 110),
            ]
            with mock.patch.object(agent, "capture_state", return_value=(frame, after_ocr_ver)), mock.patch.object(
                agent,
                "find_all_matches",
                side_effect=lambda _scr, tpl: [] if "upgrade_btn" in tpl else [(1718, 110)],
            ):
                outcome, _, _ = agent._evaluate_upgrade_tap(frame, before_ocr, before_btns, 400)
            self.assertEqual(outcome, "verified")

            # Case 2: No verified upgrade & 'builder'/'speed up' OUTSIDE popup_modal -> 'no_effect'
            after_ocr_no = [
                ("Castle", "Castle", 300, 400),
                ("Speedups", "Speedups", 1710, 400),
                ("Temporary Builders Left", "Temporary Builders Left", 180, 110),
            ]
            with mock.patch.object(agent, "capture_state", return_value=(frame, after_ocr_no)), mock.patch.object(
                agent,
                "find_all_matches",
                side_effect=lambda _scr, tpl: [(1700, 400)] if "upgrade_btn" in tpl else [],
            ):
                outcome2, _, _ = agent._evaluate_upgrade_tap(frame, before_ocr, before_btns, 400)
            self.assertEqual(outcome2, "no_effect")

            # Case 3: 'Speed Up' inside popup_modal -> 'busy_or_resources'
            after_ocr_busy = [("Speed Up", "Speed Up", 960, 500)]
            with mock.patch.object(agent, "capture_state", return_value=(frame, after_ocr_busy)), mock.patch.object(
                agent,
                "find_all_matches",
                side_effect=lambda _scr, tpl: [(1700, 400)] if "upgrade_btn" in tpl else [],
            ):
                outcome3, _, _ = agent._evaluate_upgrade_tap(frame, before_ocr, before_btns, 400)
            self.assertEqual(outcome3, "busy_or_resources")

    def test_game_state_dataclass_builder_and_sqlite_lifecycle(self):
        import sqlite3
        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import game_state as gs
            import numpy as _np

            frame = _np.zeros((1080, 1920, 3), dtype=_np.uint8)
            # Mark top-right Food HUD numeral region red to signal near warehouse cap
            frame[25:55, 860:940] = (20, 30, 220)
            now = 1_750_000_000.0
            ocr_items = [
                ("Food", "Food 1.2M", 900, 40),
                ("Wood", "Wood 850K", 1120, 40),
                ("March", "1/3", 120, 220),
            ]
            brain = {
                "active_timers": {
                    "Castle": {"duration": 600, "started_at": now - 100},
                    "Train Troops": {"duration": 180, "started_at": now - 30},
                },
                "prerequisites": {"Academy": ["Castle"]},
                "cooldowns": {"Academy": now + 900},
            }
            state = gs.build_game_state(
                ocr_items=ocr_items,
                matched_templates={"templates/builder_menu.png": [(100, 100)], "templates/alliance_help.png": [(1500, 900)]},
                screen=frame,
                brain=brain,
                screen_w=1920,
                screen_h=1080,
                timestamp=now,
            )
            self.assertEqual(state.screen_type, "city")
            self.assertTrue(state.alliance_help_available)
            self.assertEqual(state.march_slots_free, 2)
            self.assertEqual(state.resources["food"], 1_200_000)
            self.assertIn("food", state.resources_near_cap)
            self.assertEqual(state.builder_slots[0], {"idle": False, "seconds_left": 500})
            self.assertEqual(state.builder_slots[1], {"idle": True, "seconds_left": 0})
            self.assertEqual(state.troop_queues["Train Troops"], {"idle": False, "seconds_left": 150})
            self.assertEqual(state.open_prerequisites, {"Academy": ["Castle"]})

            with tempfile.TemporaryDirectory() as tmpdir:
                db_path = os.path.join(tmpdir, "game_state.db")
                with mock.patch.object(gs, "DATA_DIR", tmpdir), mock.patch.object(gs, "DB_FILE", db_path):
                    # Insert rows >90 days old first, then call log_state() and verify automatic pruning
                    stale_ts = now - (95 * 86400)
                    old_sid = gs.log_state(gs.GameState(timestamp=stale_ts, screen_type="city"), prune=False)
                    old_aid = gs.log_action("upgrade", target="Wall", params={"x": 1}, state_id=old_sid, timestamp=stale_ts)
                    gs.log_outcome(old_aid, verified=True, seconds_to_result=1.5, notes="old", timestamp=stale_ts)

                    new_sid = gs.log_state(state, now=now)
                    new_aid = gs.log_action("upgrade", target="Castle", params={"priority": 10.0}, state_id=new_sid, timestamp=now)
                    gs.log_outcome(new_aid, verified=True, seconds_to_result=2.1, notes="verified", timestamp=now)

                    counts = gs.get_table_counts()
                    self.assertEqual(counts, {"states": 1, "actions": 1, "outcomes": 1})

                    # Verify concurrent thread-safe SQLite writes under _DB_LOCK
                    def _worker(idx):
                        aid = gs.log_action("train", target=f"Queue-{idx}", state_id=new_sid, timestamp=now + idx)
                        gs.log_outcome(aid, verified=True, seconds_to_result=0.5, notes="ok", timestamp=now + idx)

                    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(6)]
                    for t in threads:
                        t.start()
                    for t in threads:
                        t.join()

                    self.assertEqual(gs.get_table_counts()["actions"], 7)
                    self.assertEqual(gs.get_table_counts()["outcomes"], 7)

                    conn = sqlite3.connect(db_path)
                    try:
                        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                        self.assertTrue({"states", "actions", "outcomes"}.issubset(tables))
                    finally:
                        conn.close()

    def test_activity_aware_pause_and_wakeup_sleep(self):
        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import game_state as gs
            import bot

            # 1. Windows GetLastInputInfo idle calculation including 32-bit DWORD wraparound
            class _FakeUser32:
                def GetLastInputInfo(self, lii_ref):
                    lii_ref._obj.dwTime = 0xFFFFFF00
                    return 1

            class _FakeKernel32:
                def GetTickCount(self):
                    return 0x00000100  # 512 ms after wraparound

            fake_windll = types.SimpleNamespace(user32=_FakeUser32(), kernel32=_FakeKernel32())
            with mock.patch.object(gs.os, "name", "nt"), mock.patch.object(gs.ctypes, "windll", fake_windll, create=True):
                idle = gs.get_user_idle_seconds()
            self.assertAlmostEqual(idle, 0.512, places=3)

            # 2. Pause while active within 10 minutes (600s); resume after >= 600s; honor launcher_config toggle
            with tempfile.TemporaryDirectory() as tmpdir:
                cfg = os.path.join(tmpdir, "launcher_config.json")
                app.save_launcher_config({"pause_on_user_active": True}, cfg)
                self.assertTrue(app.load_launcher_config(cfg)["pause_on_user_active"])

                paused, sec = gs.should_pause_for_user_activity(idle_seconds=120.0, config_path=cfg)
                self.assertTrue(paused)
                self.assertEqual(sec, 120.0)

                paused_idle, sec_idle = gs.should_pause_for_user_activity(idle_seconds=650.0, config_path=cfg)
                self.assertFalse(paused_idle)
                self.assertEqual(sec_idle, 650.0)

                app.save_launcher_config({"pause_on_user_active": False}, cfg)
                self.assertFalse(app.load_launcher_config(cfg)["pause_on_user_active"])
                paused_off, _ = gs.should_pause_for_user_activity(idle_seconds=5.0, config_path=cfg)
                self.assertFalse(paused_off)

            self.assertEqual(app.classify_log_line("2026-12-14 17:00:00 [INFO] paused: user active"), "warning")

            # 3. Event-driven wakeup calculation: min(builder, queue, march) + 10s, 600s max
            s_march, val_m, src_m = gs.compute_wakeup_sleep(next_builder_timer=300, next_queue_timer=120, next_march_return=45)
            self.assertEqual((s_march, val_m, src_m), (55.0, 45, "march"))

            s_capped, val_c, src_c = gs.compute_wakeup_sleep(next_builder_timer=950, next_queue_timer=1400)
            self.assertEqual((s_capped, val_c, src_c), (600.0, 950, "builder"))

            # 4. bot.py run() pauses when user is playing and sleeps 5s without touching ADB
            agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
            with mock.patch.object(bot, "should_pause_for_human_play", return_value=(True, "human_tap")), mock.patch.object(
                agent, "ensure_game_foreground"
            ) as mock_fg, mock.patch("time.sleep", side_effect=KeyboardInterrupt) as mock_sleep:
                with self.assertLogs("IKAgent", level="INFO") as cm:
                    agent.run()
            self.assertTrue(any("[PAUSED] You are playing - bot stepped aside." in msg for msg in cm.output))
            mock_sleep.assert_called_once_with(5)
            mock_fg.assert_not_called()


    def test_bot_game_state_telemetry_instrumentation(self):
        import sqlite3
        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import bot
            import brain_lock
            import game_state as gs
            import numpy as _np

            frame = _np.zeros((1080, 1920, 3), dtype=_np.uint8)
            with tempfile.TemporaryDirectory() as tmpdir:
                db_path = os.path.join(tmpdir, "game_state.db")
                tmp_brain = os.path.join(tmpdir, "agent_brain.json")
                tmp_default = os.path.join(tmpdir, "agent_brain.default.json")
                tmp_lock = os.path.join(tmpdir, "agent_brain.json.lock")
                with mock.patch.object(gs, "DATA_DIR", tmpdir), mock.patch.object(
                    gs, "DB_FILE", db_path
                ), mock.patch.object(brain_lock, "BRAIN_FILE", tmp_brain), mock.patch.object(
                    brain_lock, "DEFAULT_BRAIN_FILE", tmp_default
                ), mock.patch.object(brain_lock, "LOCK_FILE", tmp_lock), mock.patch("time.sleep"):
                    agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
                    agent.screen_w = 1920
                    agent.screen_h = 1080
                    agent.debug = False
                    agent.use_vision = False
                    agent.vision_model = "moondream"
                    agent.template_cache = {}
                    agent._cycle_matched_templates = {}
                    agent._last_march_timers = []
                    agent.consecutive_idle_cycles = 0
                    agent.any_template_matched_this_cycle = True
                    agent.brain = brain_lock.load_brain()

                    agent.current_state_id = agent._telemetry_log_state(
                        gs.build_game_state(screen=frame, ocr_items=[("Castle", "Castle", 200, 300)], brain=agent.brain)
                    )
                    self.assertIsNotNone(agent.current_state_id)

                    # Exercise instrumented upgrade
                    with mock.patch.object(agent, "find_and_tap", return_value=True), mock.patch.object(
                        agent, "capture_state", return_value=(frame, [("Castle", "Castle", 260, 400)])
                    ), mock.patch.object(
                        agent, "find_all_matches", side_effect=lambda _s, tpl: [(1600, 400)] if "upgrade_btn" in tpl else []
                    ), mock.patch.object(
                        agent, "_evaluate_upgrade_tap", return_value=("verified", frame, [("Castle", "Castle", 260, 400), ("", "00:10:00", 720, 400)])
                    ), mock.patch.object(
                        agent, "tap_point"
                    ), mock.patch.object(agent, "swipe_down_list"):
                        b_timer = agent.check_buildings(frame)
                    self.assertIsNone(b_timer)

                    # Exercise instrumented research
                    res_frame = _np.zeros((1080, 1920, 3), dtype=_np.uint8)
                    res_frame[240:420, 650:960] = (30, 190, 220)
                    def _res_find(_s, tpl, threshold=0.82):
                        return any(
                            k in tpl
                            for k in (
                                "academy_research_bubble",
                                "research_banner_production",
                                "research_btn_label",
                            )
                        )
                    def _res_all(_s, tpl, threshold=0.82):
                        return [(840, 320)] if "research_open_arrow" in tpl else []
                    res_ocr = [
                        ("Farm Extension", "Farm Extension", 920, 320),
                        ("0/10", "0/10", 900, 365),
                        ("Research", "Research", 1200, 820),
                    ]
                    with mock.patch.object(agent, "find_and_tap", side_effect=_res_find), mock.patch.object(
                        agent, "capture_state", return_value=(res_frame, res_ocr)
                    ), mock.patch.object(agent, "find_all_matches", side_effect=_res_all), mock.patch.object(
                        agent, "extract_active_screen_timers", side_effect=[[], [95]]
                    ), mock.patch.object(agent, "tap_text_ocr", return_value=False), mock.patch.object(
                        agent, "tap"
                    ):
                        r_timer = agent.check_academy_research(res_frame)
                    self.assertEqual(r_timer, 95)

                    # Exercise instrumented train & heal
                    tap_counts = {"train": 0}
                    def _mil_find(_s, tpl):
                        if any(k in tpl for k in ("military_menu", "train_tab", "heal_tab", "alliance_help", "back_arrow")):
                            return True
                        if "train_btn" in tpl and tap_counts["train"] == 0:
                            tap_counts["train"] += 1
                            return True
                        return False
                    def _mil_ocr(_items, words, _reg=None):
                        return words == ["Heal", "Collect", "Complete"]
                    def _mil_timers(_s, _ocr, idle_button_points=None, idle_keywords=()):
                        return [45] if "heal" in idle_keywords else [120]
                    with mock.patch.object(agent, "find_and_tap", side_effect=_mil_find), mock.patch.object(
                        agent, "tap_text_ocr", side_effect=_mil_ocr
                    ), mock.patch.object(
                        agent, "capture_state", return_value=(frame, [("Heal", "Heal", 1600, 500)])
                    ), mock.patch.object(agent, "find_all_matches", return_value=[]), mock.patch.object(
                        agent, "extract_active_screen_timers", side_effect=_mil_timers
                    ):
                        m_timer = agent.check_military_and_hospital(frame)
                    self.assertEqual(m_timer, 45)

                    # Exercise instrumented march
                    with mock.patch.object(
                        agent,
                        "find_and_tap",
                        side_effect=lambda _s, tpl, *_a, **_kw: any(
                            k in tpl for k in ("world_btn", "search_btn", "world_search_confirm_btn", "city_btn")
                        ),
                    ), mock.patch.object(
                        agent, "choose_world_activity", return_value="gnome"
                    ), mock.patch.object(agent, "tap_text_ocr", return_value=True), mock.patch.object(
                        agent, "_locate_and_tap_world_target", return_value=True
                    ), mock.patch.object(
                        agent, "capture_state", return_value=(frame, [("", "01:15", 200, 250)])
                    ):
                        w_timer = agent.farm_world_and_gnomes(frame, [])
                    self.assertEqual(w_timer, 75)

                    conn = sqlite3.connect(db_path)
                    try:
                        acts = [r[0] for r in conn.execute("SELECT action FROM actions ORDER BY id").fetchall()]
                        outs = conn.execute("SELECT verified FROM outcomes ORDER BY id").fetchall()
                    finally:
                        conn.close()
                    self.assertTrue({"upgrade", "research", "train", "heal", "march"}.issubset(set(acts)), acts)
                    self.assertEqual(len(outs), len(acts))
                    self.assertTrue(all(row[0] == 1 for row in outs))


    def test_shadow_human_tap_mapping_and_prediction_matching(self):
        import sqlite3
        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import brain_lock
            import game_state as gs
            import teach_agent as ta

            # 1. Canonical action mapping across all 8 required forms
            self.assertEqual(
                ta.classify_human_tap_action(
                    [("Castle Lv.10", 280, 400), ("Upgrade", 1500, 400)], 1500, 400, 1920, 1080
                ),
                ("upgrade:Castle", "Castle", "builders"),
            )
            cases = [
                ("Train", ("train", "Train Troops", "troops")),
                ("Heal", ("heal", "Heal Wounded", "troops")),
                ("Research", ("research", "Academy Research", "research")),
                ("Gather", ("gather", "Resource Gathering", "world")),
                ("Gnome", ("gnome_hunt", "Gnome Hunting", "world")),
                ("Help", ("alliance_help", "Alliance Help", "")),
                ("Collect", ("collect", "Collect Troops", "troops")),
            ]
            for word, expected in cases:
                self.assertEqual(
                    ta.classify_human_tap_action([(word, 900, 500)], 900, 500, 1920, 1080),
                    expected,
                )

            with tempfile.TemporaryDirectory() as tmpdir:
                db_path = os.path.join(tmpdir, "game_state.db")
                tmp_brain = os.path.join(tmpdir, "agent_brain.json")
                tmp_default = os.path.join(tmpdir, "agent_brain.default.json")
                tmp_lock = os.path.join(tmpdir, "agent_brain.json.lock")
                with mock.patch.object(gs, "DATA_DIR", tmpdir), mock.patch.object(
                    gs, "DB_FILE", db_path
                ), mock.patch.object(brain_lock, "BRAIN_FILE", tmp_brain), mock.patch.object(
                    brain_lock, "DEFAULT_BRAIN_FILE", tmp_default
                ), mock.patch.object(brain_lock, "LOCK_FILE", tmp_lock):
                    brain = brain_lock.load_brain()
                    t0 = 1_750_000_000.0

                    # 2. 5-minute prediction only runs while user is active & >=5m since last prediction
                    self.assertIsNone(ta.run_shadow_prediction_tick(brain=brain, now=t0, idle_seconds=900.0, last_touch_ts=0.0))
                    pred_id = ta.run_shadow_prediction_tick(brain=brain, now=t0, idle_seconds=12.0)
                    self.assertIsNotNone(pred_id)
                    # Within 5 minutes (120s later) must skip duplicate prediction
                    self.assertIsNone(ta.run_shadow_prediction_tick(brain=brain, now=t0 + 120.0, idle_seconds=10.0))
                    # After 5 minutes (305s later) stores a fresh shadow_prediction
                    pred_id2 = ta.run_shadow_prediction_tick(brain=brain, now=t0 + 305.0, idle_seconds=10.0)
                    self.assertIsNotNone(pred_id2)

                    # 3. Human actions match vs mismatch against latest shadow_prediction
                    # Default planner predicts builders->upgrade:Castle, troops->collect
                    res_match = gs.record_human_action_and_compare("upgrade:Castle", target="Castle", timestamp=t0 + 320.0)
                    self.assertTrue(res_match["match"])
                    self.assertEqual(res_match["decision_type"], "builders")

                    res_miss = gs.record_human_action_and_compare("upgrade:Wall", target="Wall", timestamp=t0 + 340.0)
                    self.assertFalse(res_miss["match"])
                    self.assertEqual(res_miss["decision_type"], "builders")

                    conn = sqlite3.connect(db_path)
                    try:
                        rows = conn.execute(
                            'SELECT source, action, decision_type, "match" FROM actions ORDER BY id'
                        ).fetchall()
                    finally:
                        conn.close()
                    self.assertEqual(rows[0][0], "shadow_prediction")
                    self.assertEqual(rows[-2], ("human", "upgrade:Castle", "builders", 1))
                    self.assertEqual(rows[-1], ("human", "upgrade:Wall", "builders", 0))

    def test_informational_agreement_stats_and_no_autonomy_gating(self):
        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import bot
            import brain_lock
            import game_state as gs

            # Autonomy gating functions & keys are removed completely
            self.assertFalse(hasattr(brain_lock, "can_promote_to_auto"))
            self.assertFalse(hasattr(brain_lock, "compute_autonomy_level"))
            self.assertFalse(hasattr(brain_lock, "set_manual_autonomy_level"))
            self.assertFalse(hasattr(brain_lock, "sync_autonomy_from_shadow_stats"))
            self.assertFalse(hasattr(bot, "should_skip_decision_type"))
            self.assertFalse(hasattr(bot, "get_decision_type_autonomy"))

            with tempfile.TemporaryDirectory() as tmpdir:
                db_path = os.path.join(tmpdir, "game_state.db")
                tmp_brain = os.path.join(tmpdir, "agent_brain.json")
                tmp_default = os.path.join(tmpdir, "agent_brain.default.json")
                tmp_lock = os.path.join(tmpdir, "agent_brain.json.lock")
                with mock.patch.object(gs, "DATA_DIR", tmpdir), mock.patch.object(
                    gs, "DB_FILE", db_path
                ), mock.patch.object(brain_lock, "BRAIN_FILE", tmp_brain), mock.patch.object(
                    brain_lock, "DEFAULT_BRAIN_FILE", tmp_default
                ), mock.patch.object(brain_lock, "LOCK_FILE", tmp_lock):
                    brain = brain_lock.load_brain()
                    self.assertNotIn("autonomy_level", brain)
                    self.assertNotIn("autonomy_manual_overrides", brain)
                    t0 = 1_750_000_000.0
                    gs.record_shadow_prediction(brain, now=t0)

                    # Informational agreement stats still accumulate in SQLite without writing autonomy keys
                    for i in range(10):
                        gs.record_human_action_and_compare("upgrade:Wall", target="Wall", timestamp=t0 + 1 + i)
                    for i in range(10):
                        gs.record_human_action_and_compare("upgrade:Castle", target="Castle", timestamp=t0 + 20 + i)
                    st = gs.get_decision_type_stats("builders")
                    self.assertEqual(st["total"], 20)
                    self.assertEqual(st["matches"], 10)
                    self.assertEqual(st["rolling_agreement_pct"], 50.0)
                    reloaded = brain_lock.load_brain()
                    self.assertNotIn("autonomy_level", reloaded)
                    self.assertNotIn("autonomy_manual_overrides", reloaded)

                    # bot.run() executes ALL 4 stages unconditionally (never skips by autonomy)
                    fake_frame = object()
                    agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
                    agent.screen_w = 1920
                    agent.screen_h = 1080
                    agent.debug = False
                    agent.use_vision = False
                    agent.use_ollama_planner = False
                    agent.vision_model = "moondream"
                    agent.template_cache = {}
                    agent._cycle_matched_templates = {}
                    agent._last_march_timers = []
                    agent.current_state_id = None
                    agent.last_game_state = None
                    agent.consecutive_idle_cycles = 0
                    agent.any_template_matched_this_cycle = False
                    agent.brain = reloaded

                    def _mark_cycle_ok(*_a, **_kw):
                        agent.any_template_matched_this_cycle = True

                    with mock.patch.object(bot, "should_pause_for_human_play", return_value=(False, "human_idle")), mock.patch.object(
                        agent, "ensure_game_foreground", return_value=True
                    ), mock.patch.object(
                        agent, "capture_state", return_value=(fake_frame, [("Castle", "Castle", 260, 400)])
                    ), mock.patch.object(
                        agent, "clear_popups"
                    ), mock.patch.object(
                        agent, "check_city_claims", side_effect=_mark_cycle_ok
                    ), mock.patch.object(
                        agent, "check_buildings", return_value=60
                    ) as m_bld, mock.patch.object(
                        agent, "check_military_and_hospital", return_value=120
                    ) as m_mil, mock.patch.object(
                        agent, "check_academy_research", return_value=180
                    ) as m_res, mock.patch.object(
                        agent, "farm_world_and_gnomes", return_value=90
                    ) as m_wld, mock.patch.object(
                        agent, "recover_to_city"
                    ), mock.patch("time.sleep", side_effect=KeyboardInterrupt):
                        agent.run()

                    m_bld.assert_called_once()
                    m_mil.assert_called_once()
                    m_res.assert_called_once()
                    m_wld.assert_called_once()


    def test_planner_enumerate_prompt_validate_and_mocked_http_server(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        import sqlite3
        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import game_state as gs
            import planner

            now = 1_750_000_000.0
            state = gs.GameState(
                timestamp=now,
                builder_slots=[{"idle": True, "seconds_left": 0}, {"idle": False, "seconds_left": 120}],
                resources={"food": 1_200_000, "wood": 800_000},
                resources_near_cap=["food"],
                march_slots_free=2,
                troop_queues={
                    "Train Troops": {"idle": True, "seconds_left": 0},
                    "Heal Wounded": {"idle": False, "seconds_left": 45},
                    "Academy Research": {"idle": True, "seconds_left": 0},
                },
                alliance_help_available=True,
                open_prerequisites={"Castle": ["Wall"]},
                screen_type="city",
            )
            brain = {
                "building_scores": {"Castle": 10.0, "Wall": 8.5, "Farm": 3.0},
                "task_scores": {"Train Troops": 9.0, "Academy Research": 8.5, "Resource Gathering": 7.5, "Gnome Hunting": 7.0},
                "prerequisites": {"Castle": ["Wall"]},
                "cooldowns": {"Castle": now + 1800},  # Castle on cooldown must be excluded
                "active_timers": {},
            }

            # 1. enumerate_legal_actions excludes cooldown Castle & busy Heal Wounded queue
            legal = planner.enumerate_legal_actions(state, brain, now=now, skills=[])
            ids = [a["id"] for a in legal]
            self.assertNotIn("upgrade:Castle", ids)
            self.assertNotIn("heal", ids)
            self.assertIn("upgrade:Wall", ids)
            self.assertIn("train", ids)
            self.assertIn("research", ids)
            self.assertIn("gather", ids)
            self.assertIn("gnome_hunt", ids)
            for item in legal:
                self.assertEqual(set(item.keys()), {"id", "type", "target", "est_seconds", "cost_summary"})

            # Zero idle builders + zero march slots -> no builders & no world actions
            busy_state = gs.GameState(
                timestamp=now,
                builder_slots=[{"idle": False, "seconds_left": 50}, {"idle": False, "seconds_left": 90}],
                march_slots_free=0,
                troop_queues={"Train Troops": {"idle": False, "seconds_left": 30}},
            )
            self.assertEqual(planner.enumerate_legal_actions(busy_state, brain, now=now, skills=[]), [])

            # 2. build_prompt includes rules, outcomes, legal actions, zero coordinates
            prompt = planner.build_prompt(
                state,
                legal[:4],
                top_playbook_rules=["Rule A: prioritize Wall", "Rule B: save gems"],
                last_10_outcomes=[{"action": "upgrade", "target": "Farm", "verified": True, "notes": "ok"}],
            )
            self.assertIn("Rule A: prioritize Wall", prompt)
            self.assertIn("upgrade(Farm) verified=True", prompt)
            self.assertIn("upgrade:Wall", prompt)
            self.assertNotIn("scaled_x", prompt)

            # 3. validate_plan rules (legal, confidence >= 0.5, no gems, no research blocking Castle, no march w/ wounded)
            ok, _ = planner.validate_plan(
                {"action_id": "upgrade:Wall", "reason": "Unlocks Castle prerequisite", "confidence": 0.85},
                legal,
                game_state=state,
                brain=brain,
            )
            self.assertTrue(ok)
            self.assertFalse(planner.validate_plan({"action_id": "upgrade:Fake", "reason": "hallucinated", "confidence": 0.99}, legal, state, brain)[0])
            self.assertFalse(planner.validate_plan({"action_id": "upgrade:Wall", "reason": "low conf", "confidence": 0.49}, legal, state, brain)[0])
            self.assertFalse(planner.validate_plan({"action_id": "upgrade:Wall", "reason": "spend 200 gems now", "confidence": 0.9}, legal, state, brain)[0])
            ok_res, r_res = planner.validate_plan({"action_id": "research", "reason": "start tech", "confidence": 0.9}, legal, state, brain)
            self.assertFalse(ok_res)
            self.assertIn("research_blocks_castle_prerequisite", r_res)

            wounded_state = gs.GameState(
                timestamp=now,
                builder_slots=[{"idle": True, "seconds_left": 0}],
                march_slots_free=2,
                troop_queues={"Heal Wounded": {"idle": True, "seconds_left": 0, "has_wounded": True}},
            )
            w_legal = planner.enumerate_legal_actions(wounded_state, brain, now=now, skills=[])
            ok_m, r_m = planner.validate_plan({"action_id": "gather", "reason": "farm food", "confidence": 0.9}, w_legal, wounded_state, brain)
            self.assertFalse(ok_m)
            self.assertIn("march_with_wounded_troops", r_m)

            # 4. Real local HTTP mocked Ollama server for valid, invalid JSON, hallucinated action_id, and offline fallback
            server_state = {"mode": "valid", "requests": []}

            class _Handler(BaseHTTPRequestHandler):
                def do_POST(self):
                    length = int(self.headers.get("Content-Length", "0"))
                    body = json.loads(self.rfile.read(length).decode("utf-8"))
                    server_state["requests"].append(body)
                    mode = server_state["mode"]
                    if mode == "valid":
                        content = json.dumps({"action_id": "train", "reason": "Keep barracks training", "confidence": 0.88})
                    elif mode == "hallucinated":
                        content = json.dumps({"action_id": "upgrade:DragonCitadel", "reason": "Hallucinated", "confidence": 0.95})
                    else:
                        content = "INVALID JSON {{{"
                    resp_bytes = json.dumps({"message": {"role": "assistant", "content": content}}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(resp_bytes)))
                    self.end_headers()
                    self.wfile.write(resp_bytes)

                def log_message(self, *_args):
                    pass

            srv = HTTPServer(("127.0.0.1", 0), _Handler)
            port = srv.server_port
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                url = f"http://127.0.0.1:{port}/api/chat"
                with tempfile.TemporaryDirectory() as tmpdir:
                    db_path = os.path.join(tmpdir, "game_state.db")
                    cfg_path = os.path.join(tmpdir, "launcher_config.json")
                    app.save_launcher_config({"vision_model": "qwen2.5vl:3b", "use_ollama_planner": True}, cfg_path)
                    with mock.patch.object(gs, "DATA_DIR", tmpdir), mock.patch.object(
                        gs, "DB_FILE", db_path
                    ), mock.patch.object(planner, "DATA_DIR", tmpdir):
                        sid = gs.log_state(state)

                        # a) Valid Ollama structured output
                        server_state["mode"] = "valid"
                        res_ok = planner.plan_next_action(state, brain, legal_actions=legal, state_id=sid, url=url, config_path=cfg_path, db_path=db_path)
                        self.assertFalse(res_ok["fallback_used"])
                        self.assertEqual(res_ok["chosen"], "train")
                        self.assertEqual(res_ok["confidence"], 0.88)
                        req_payload = server_state["requests"][-1]
                        self.assertEqual(req_payload["model"], "qwen2.5vl:3b")
                        self.assertEqual(req_payload["options"]["temperature"], 0.2)
                        self.assertEqual(req_payload["format"], planner.PLAN_JSON_SCHEMA)

                        # b) Invalid JSON -> deterministic score fallback ('train' is top 9.0 among legal actions)
                        server_state["mode"] = "invalid_json"
                        with self.assertLogs("IKPlanner", level="WARNING") as cm_bad:
                            res_bad = planner.plan_next_action(state, brain, legal_actions=legal, state_id=sid, url=url, config_path=cfg_path, db_path=db_path)
                        self.assertTrue(res_bad["fallback_used"])
                        self.assertIn("invalid_json", res_bad["reason"])
                        self.assertTrue(any("invalid_json" in m for m in cm_bad.output))

                        # c) Hallucinated action_id -> validation fails & falls back
                        server_state["mode"] = "hallucinated"
                        with self.assertLogs("IKPlanner", level="WARNING") as cm_hal:
                            res_hal = planner.plan_next_action(state, brain, legal_actions=legal, state_id=sid, url=url, config_path=cfg_path, db_path=db_path)
                        self.assertTrue(res_hal["fallback_used"])
                        self.assertIn("illegal_action_id", res_hal["reason"])
                        self.assertTrue(any("illegal_action_id" in m for m in cm_hal.output))

                        # d) Offline / unreachable Ollama -> fallback cleanly
                        with self.assertLogs("IKPlanner", level="WARNING") as cm_off:
                            res_off = planner.plan_next_action(state, brain, legal_actions=legal, state_id=sid, url="http://127.0.0.1:9/api/chat", timeout=0.5, config_path=cfg_path, db_path=db_path)
                        self.assertTrue(res_off["fallback_used"])
                        self.assertTrue(any("ollama_offline" in m or "ollama_timeout" in m for m in cm_off.output))

                        conn = sqlite3.connect(db_path)
                        try:
                            dec_rows = conn.execute(
                                "SELECT state_id, chosen, reason, confidence, fallback_used FROM planner_decisions ORDER BY id"
                            ).fetchall()
                        finally:
                            conn.close()
                        self.assertEqual(len(dec_rows), 4)
                        self.assertEqual(dec_rows[0][0], sid)
                        self.assertEqual(dec_rows[0][1], "train")
                        self.assertEqual(dec_rows[0][4], 0)
                        self.assertTrue(all(r[4] == 1 for r in dec_rows[1:]))
            finally:
                srv.shutdown()
                srv.server_close()

    def test_bot_ollama_planner_toggle_passes_all_legal_actions(self):
        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import bot
            import game_state as gs

            agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
            agent.screen_w = 1920
            agent.screen_h = 1080
            agent.current_state_id = 7
            agent._planner_world_override = None
            agent.brain = {
                "building_scores": {"Castle": 10.0, "Wall": 8.5},
                "task_scores": {
                    "Alliance Help": 10.0,
                    "Collect Troops": 9.5,
                    "Train Troops": 9.0,
                    "Academy Research": 8.5,
                    "Heal Wounded": 8.0,
                    "Resource Gathering": 7.5,
                    "Gnome Hunting": 7.0,
                },
                "prerequisites": {},
                "cooldowns": {},
                "active_timers": {},
            }
            st = gs.GameState(
                builder_slots=[{"idle": True, "seconds_left": 0}],
                troop_queues={"Train Troops": {"idle": True, "seconds_left": 0}},
                march_slots_free=1,
            )

            # 1. Toggle OFF -> does NOT call plan_next_action
            agent.use_ollama_planner = False
            with mock.patch.object(bot, "plan_next_action") as mock_plan:
                plan, dec = agent.select_planner_stage_order(st, base_plan=["city_claims", "buildings", "military", "research", "world"])
            mock_plan.assert_not_called()
            self.assertIsNone(dec)
            self.assertEqual(plan[0], "city_claims")

            # 2. Toggle ON -> passes ALL legal actions (including builders) and promotes planner's chosen world stage
            agent.use_ollama_planner = True
            with mock.patch.object(
                bot,
                "plan_next_action",
                return_value={"chosen": "gnome_hunt", "chosen_type": "world", "chosen_target": "Gnome Hunting", "reason": "AP full", "confidence": 0.9, "fallback_used": False},
            ) as mock_plan:
                plan2, dec2 = agent.select_planner_stage_order(st, base_plan=["city_claims", "buildings", "military", "research", "world"])
            passed_legal = mock_plan.call_args.kwargs["legal_actions"]
            self.assertTrue(any(a["type"] == "builders" for a in passed_legal))
            self.assertEqual(plan2[:2], ["city_claims", "world"])
            self.assertEqual(agent.choose_world_activity(), "gnome")
            self.assertEqual(dec2["chosen"], "gnome_hunt")


    def test_memory_playbook_decay_pruning_pinned_and_merge(self):
        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import game_state as gs
            import memory as mem

            with tempfile.TemporaryDirectory() as tmpdir:
                db_path = os.path.join(tmpdir, "game_state.db")
                with mock.patch.object(gs, "DATA_DIR", tmpdir), mock.patch.object(gs, "DB_FILE", db_path):
                    t0 = 1_750_000_000.0
                    # 1. Duplicate rule merge increases evidence_count instead of adding a new row
                    r1 = mem.add_or_merge_playbook_rule("Always prioritize Castle upgrades first", "builders", evidence_count=2, confidence=0.75, now=t0, db_path=db_path)
                    r2 = mem.add_or_merge_playbook_rule("Always prioritize Castle upgrades first!", "builders", evidence_count=3, confidence=0.8, now=t0 + 10, db_path=db_path)
                    self.assertFalse(r1["merged"])
                    self.assertTrue(r2["merged"])
                    self.assertEqual(r2["evidence_count"], 5)

                    # 2. Pinned rule with low confidence is NEVER pruned by decay or max-60 overflow
                    pinned_res = mem.add_or_merge_playbook_rule(
                        "Pinned core safety rule: never spend gems",
                        "general",
                        evidence_count=1,
                        confidence=0.10,
                        pinned=True,
                        now=t0,
                        db_path=db_path,
                    )
                    unpinned_weak = mem.add_or_merge_playbook_rule(
                        "Unpinned decaying rule for wood farm",
                        "world",
                        evidence_count=1,
                        confidence=0.30,
                        pinned=False,
                        now=t0,
                        db_path=db_path,
                    )
                    # Advance 15 days -> 0.30 * (0.98 ** 15) ~= 0.2216 < 0.25 -> weak unpinned pruned, pinned kept
                    dec_rep = mem.apply_confidence_decay(now=t0 + 15 * 86400.0, prune=True, db_path=db_path)
                    self.assertGreaterEqual(dec_rep["pruned"], 1)
                    remaining_ids = {r["id"] for r in mem.list_playbook_rules(db_path=db_path)}
                    self.assertIn(pinned_res["id"], remaining_ids)
                    self.assertNotIn(unpinned_weak["id"], remaining_ids)

                    # 3. Overflow > 60 rules caps total at 60 while keeping user-pinned rule intact
                    import hashlib
                    for idx in range(65):
                        tag = hashlib.sha1(f"unique-{idx}".encode()).hexdigest()[:12]
                        tag2 = hashlib.md5(f"strat-{idx}".encode()).hexdigest()[:12]
                        mem.add_or_merge_playbook_rule(
                            f"Policy {tag} balances garrison {tag2} step {idx}",
                            "builders",
                            evidence_count=2,
                            confidence=0.6 + (idx % 20) * 0.01,
                            now=t0 + 16 * 86400.0 + idx,
                            db_path=db_path,
                        )
                    all_rules = mem.list_playbook_rules(db_path=db_path)
                    self.assertEqual(len(all_rules), 60)
                    self.assertIn(pinned_res["id"], {r["id"] for r in all_rules})

    def test_memory_reflect_daily_embeddings_retrieval_and_fallback(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import game_state as gs
            import memory as mem

            server_state = {"embed_fail": False, "chat_bodies": [], "embed_models": []}

            def _fake_embed_vec(txt):
                low = txt.lower()
                return [
                    1.0 if ("heal" in low or "wounded" in low) else 0.0,
                    1.0 if ("castle" in low or "wall" in low) else 0.0,
                    1.0 if ("gather" in low or "resource" in low) else 0.0,
                ]

            class _Handler(BaseHTTPRequestHandler):
                def do_POST(self):
                    length = int(self.headers.get("Content-Length", "0"))
                    body = json.loads(self.rfile.read(length).decode("utf-8"))
                    if self.path.endswith("/api/embeddings"):
                        if server_state["embed_fail"]:
                            self.send_response(503)
                            self.end_headers()
                            return
                        server_state["embed_models"].append(body.get("model"))
                        vec = _fake_embed_vec(body.get("prompt", ""))
                        out = json.dumps({"embedding": vec}).encode("utf-8")
                    else:
                        server_state["chat_bodies"].append(body)
                        rules_payload = {
                            "rules": [
                                {"decision_type": "world", "rule_text": "Heal wounded troops before dispatching any march", "evidence": 4},
                                {"decision_type": "builders", "rule_text": "Build Wall prerequisite before attempting Castle upgrade", "evidence": 3},
                                {"decision_type": "world", "rule_text": "Gather food and wood when march slots are free", "evidence": 2},
                            ]
                        }
                        out = json.dumps({"message": {"role": "assistant", "content": json.dumps(rules_payload)}}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(out)))
                    self.end_headers()
                    self.wfile.write(out)

                def log_message(self, *_args):
                    pass

            srv = HTTPServer(("127.0.0.1", 0), _Handler)
            port = srv.server_port
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                chat_url = f"http://127.0.0.1:{port}/api/chat"
                embed_url = f"http://127.0.0.1:{port}/api/embeddings"
                with tempfile.TemporaryDirectory() as tmpdir:
                    db_path = os.path.join(tmpdir, "game_state.db")
                    cfg_path = os.path.join(tmpdir, "launcher_config.json")
                    app.save_launcher_config({"vision_model": "moondream", "embedding_model": "nomic-embed-text"}, cfg_path)
                    with mock.patch.object(gs, "DATA_DIR", tmpdir), mock.patch.object(gs, "DB_FILE", db_path), mock.patch.object(mem, "DATA_DIR", tmpdir):
                        now = 1_750_100_000.0
                        sid = gs.log_state(gs.GameState(timestamp=now - 1000, screen_type="city"), db_path=db_path)
                        aid = gs.log_action("upgrade", target="Castle", state_id=sid, db_path=db_path, timestamp=now - 900)
                        gs.log_outcome(aid, verified=False, seconds_to_result=1.5, notes="blocked_popup prereqs=['Wall']", db_path=db_path, timestamp=now - 898)

                        # 1. Idle < 10m -> reflect_daily skips
                        r_short = mem.reflect_daily(bot_idle_seconds=300.0, now=now, url=chat_url, embed_url=embed_url, config_path=cfg_path, db_path=db_path)
                        self.assertFalse(r_short["ran"])
                        self.assertEqual(r_short["reason"], "not_idle_10m")

                        # 2. Idle >= 10m -> sends aggregated summary (no screenshots), saves 3 rules
                        r_ok = mem.reflect_daily(bot_idle_seconds=700.0, now=now, url=chat_url, embed_url=embed_url, config_path=cfg_path, db_path=db_path)
                        self.assertTrue(r_ok["ran"])
                        self.assertEqual(r_ok["added"], 3)
                        prompt_sent = server_state["chat_bodies"][0]["messages"][-1]["content"]
                        self.assertIn("states_total", prompt_sent)
                        self.assertNotIn("base64", prompt_sent)

                        # 3. Within 24h -> reflect_daily skips
                        r_dup = mem.reflect_daily(bot_idle_seconds=900.0, now=now + 3600.0, url=chat_url, embed_url=embed_url, config_path=cfg_path, db_path=db_path)
                        self.assertFalse(r_dup["ran"])
                        self.assertEqual(r_dup["reason"], "ran_within_24h")

                        # 4. Retrieval via /api/embeddings cosine similarity ranks heal rule #1
                        top_emb, mode_emb = mem.retrieve_top_playbook_rules("heal wounded troops", top_k=5, db_path=db_path, embed_url=embed_url, config_path=cfg_path)
                        self.assertEqual(mode_emb, "embeddings")
                        self.assertIn("Heal wounded", top_emb[0]["rule_text"])
                        self.assertIn("nomic-embed-text", server_state["embed_models"])

                        # 5. Embeddings fail -> graceful fallback to keyword overlap ranking Castle/Wall #1
                        server_state["embed_fail"] = True
                        top_kw, mode_kw = mem.retrieve_top_playbook_rules("Castle Wall prerequisite upgrade", top_k=5, db_path=db_path, embed_url=embed_url, config_path=cfg_path)
                        self.assertEqual(mode_kw, "keyword_fallback")
                        self.assertIn("Castle", top_kw[0]["rule_text"])
            finally:
                srv.shutdown()
                srv.server_close()

    def test_memory_skill_library_and_planner_skill_action(self):
        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import bot
            import game_state as gs
            import memory as mem
            import planner

            with tempfile.TemporaryDirectory() as tmpdir:
                db_path = os.path.join(tmpdir, "game_state.db")
                with mock.patch.object(gs, "DATA_DIR", tmpdir), mock.patch.object(gs, "DB_FILE", db_path):
                    t0 = 1_750_200_000.0
                    sid = gs.log_state(gs.GameState(timestamp=t0, screen_type="city"), db_path=db_path)
                    # Verified 2-step routine executed 5 consecutive times
                    for cycle_i in range(5):
                        a1 = gs.log_action("upgrade", target="Wall", state_id=sid, db_path=db_path, timestamp=t0 + cycle_i * 10)
                        gs.log_outcome(a1, verified=True, seconds_to_result=1.2, notes="ok", db_path=db_path, timestamp=t0 + cycle_i * 10 + 1)
                        a2 = gs.log_action("train", target="Train Troops", state_id=sid, db_path=db_path, timestamp=t0 + cycle_i * 10 + 2)
                        gs.log_outcome(a2, verified=True, seconds_to_result=1.0, notes="ok", db_path=db_path, timestamp=t0 + cycle_i * 10 + 3)

                    stored = mem.detect_and_store_skills_from_history(db_path=db_path, now=t0 + 100)
                    self.assertTrue(len(stored) >= 1)
                    sk = stored[0]
                    self.assertEqual(sk["steps"], ["upgrade:Wall", "train"])
                    self.assertEqual(sk["success_rate"], 1.0)

                    # Planner includes skill_id when constituent actions are legal
                    st = gs.GameState(
                        timestamp=t0 + 120,
                        builder_slots=[{"idle": True, "seconds_left": 0}],
                        troop_queues={"Train Troops": {"idle": True, "seconds_left": 0}},
                        march_slots_free=1,
                    )
                    brain = {"building_scores": {"Wall": 8.5}, "task_scores": {"Train Troops": 9.0}, "autonomy_level": {"builders": "auto", "troops": "auto", "research": "auto", "world": "auto"}}
                    legal = planner.enumerate_legal_actions(st, brain, now=t0 + 120, db_path=db_path)
                    self.assertIn(sk["skill_id"], [a["id"] for a in legal])

                    agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
                    agent.screen_w, agent.screen_h = 1920, 1080
                    agent.current_state_id = sid
                    agent._planner_world_override = None
                    agent.use_ollama_planner = True
                    agent.brain = brain
                    with mock.patch.object(bot, "enumerate_legal_actions", return_value=legal), mock.patch.object(
                        bot,
                        "plan_next_action",
                        return_value={"chosen": sk["skill_id"], "chosen_type": "general", "chosen_target": sk["name"], "reason": "Verified skill", "confidence": 0.92, "fallback_used": False},
                    ), mock.patch.object(bot, "get_skill_by_id", return_value=sk):
                        plan, dec = agent.select_planner_stage_order(st, base_plan=["city_claims", "research", "world", "buildings", "military"])
                    self.assertEqual(dec["chosen"], sk["skill_id"])
                    self.assertEqual(plan[1:3], ["buildings", "military"])


    def test_progress_reward_epsilon_greedy_and_clamping(self):
        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import brain_lock

            r_ver_long = brain_lock.compute_progress_reward("verified", verified_timer_sec=3600, idle_builder_seconds=0.0)
            r_ver_idle = brain_lock.compute_progress_reward("verified", verified_timer_sec=3600, idle_builder_seconds=3600.0)
            self.assertGreater(r_ver_long, r_ver_idle)
            self.assertGreater(r_ver_idle, 0.0)

            r_no = brain_lock.compute_progress_reward("no_effect", idle_builder_seconds=600.0)
            r_blk = brain_lock.compute_progress_reward("blocked_popup", idle_builder_seconds=0.0)
            r_idle = brain_lock.compute_progress_reward("builder_idle", idle_builder_seconds=1800.0)
            self.assertLess(r_no, 0.0)
            self.assertLess(r_blk, 0.0)
            self.assertLess(r_idle, 0.0)

            cands = [(10.0, "Castle"), (8.5, "Wall"), (4.0, "Farm")]
            self.assertEqual(brain_lock.select_epsilon_greedy(cands, epsilon=0.1, rng_value=0.25), ((10.0, "Castle"), False))
            chosen_exp, did_exp = brain_lock.select_epsilon_greedy(cands, epsilon=0.1, rng_value=0.05, choice_index=2)
            self.assertTrue(did_exp)
            self.assertEqual(chosen_exp, (4.0, "Farm"))

            with tempfile.TemporaryDirectory() as tmpdir:
                tmp_brain = os.path.join(tmpdir, "agent_brain.json")
                tmp_default = os.path.join(tmpdir, "agent_brain.default.json")
                tmp_lock = os.path.join(tmpdir, "agent_brain.json.lock")
                with mock.patch.object(brain_lock, "BRAIN_FILE", tmp_brain), mock.patch.object(
                    brain_lock, "DEFAULT_BRAIN_FILE", tmp_default
                ), mock.patch.object(brain_lock, "LOCK_FILE", tmp_lock):
                    # Verify scores stay clamped within [-5.0, 10.0] across large rewards/penalties
                    b1 = brain_lock.save_brain(building_deltas={"Castle": 50.0, "Farm": -50.0})
                    self.assertEqual(b1["building_scores"]["Castle"], 10.0)
                    self.assertEqual(b1["building_scores"]["Farm"], -5.0)

    def test_brain_snapshot_keeps_all_versions_and_rollback(self):
        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import brain_lock

            with tempfile.TemporaryDirectory() as tmpdir:
                tmp_brain = os.path.join(tmpdir, "agent_brain.json")
                tmp_default = os.path.join(tmpdir, "agent_brain.default.json")
                tmp_lock = os.path.join(tmpdir, "agent_brain.json.lock")
                vdir = os.path.join(tmpdir, "brain_versions")
                with mock.patch.object(brain_lock, "BRAIN_FILE", tmp_brain), mock.patch.object(
                    brain_lock, "DEFAULT_BRAIN_FILE", tmp_default
                ), mock.patch.object(brain_lock, "LOCK_FILE", tmp_lock), mock.patch.object(
                    brain_lock, "BRAIN_VERSIONS_DIR", vdir
                ):
                    t0 = 1_750_000_000.0
                    created_names = []
                    for i in range(18):
                        brain_lock.save_brain(building_deltas={"Farm": 0.1})
                        name = brain_lock.snapshot_brain_version(label=f"v{i}", now=t0 + i * 60.0)
                        created_names.append(name)

                    versions = brain_lock.list_brain_versions()
                    # Keeps EVERY snapshot — never prunes old backups
                    self.assertEqual(len(versions), 18)
                    self.assertIn(created_names[0], versions)
                    self.assertIn(created_names[3], versions)
                    self.assertIn(created_names[-1], versions)

                    # Mutate Castle priority and rollback to snapshot v4 (created_names[4])
                    snap_target = created_names[4]
                    expected_farm = json.loads(open(os.path.join(vdir, snap_target), "r", encoding="utf-8").read())["building_scores"]["Farm"]
                    brain_lock.save_brain(building_deltas={"Castle": -9.0, "Farm": -10.0})
                    self.assertEqual(brain_lock.load_brain()["building_scores"]["Castle"], 1.0)

                    restored = brain_lock.rollback_brain(snap_target)
                    self.assertEqual(restored["building_scores"]["Castle"], 10.0)
                    self.assertEqual(restored["building_scores"]["Farm"], expected_farm)

    def test_sqlite_daily_metrics_and_3_day_regression_warning(self):
        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import game_state as gs
            import memory as mem

            with tempfile.TemporaryDirectory() as tmpdir:
                db_path = os.path.join(tmpdir, "game_state.db")
                with mock.patch.object(gs, "DATA_DIR", tmpdir), mock.patch.object(gs, "DB_FILE", db_path):
                    now = 1_750_600_000.0
                    lt = time.localtime(now)
                    today_mid = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, lt.tm_wday, lt.tm_yday, lt.tm_isdst))
                    start_mid = today_mid - 6 * 86400.0

                    # Record a nightly learning update on day 2
                    learning_ts = start_mid + 2 * 86400.0 + 3600.0
                    mem.init_memory_db(db_path=db_path)
                    with gs._db_connection(db_path) as conn:
                        conn.execute(
                            "INSERT INTO memory_meta (key, value) VALUES ('last_learning_update_at', ?)",
                            (str(learning_ts),),
                        )

                    # Days 2..6 worsening builder_idle_pct (25 -> 50 -> 75 -> 100 on days 3, 4, 5, 6), blocked_rate, fallback_rate, upgrades_per_day
                    # Day 3: 1 idle/4 slots (25%), 4 upgrades, 0 wasted, 0% blocked, 0 recoveries, 0% fallback
                    # Day 4: 2 idle/4 slots (50%), 3 upgrades, 1 wasted, 25% blocked, 1 recovery, 25% fallback
                    # Day 5: 3 idle/4 slots (75%), 2 upgrades, 2 wasted, 50% blocked, 2 recoveries, 50% fallback
                    # Day 6: 4 idle/4 slots (100%), 1 upgrade, 3 wasted, 75% blocked, 3 recoveries, 75% fallback
                    for day_off, (idle_cnt, upg_ok, upg_blk, wasted, recov, fb_cnt) in (
                        (3, (1, 4, 0, 0, 0, 0)),
                        (4, (2, 3, 1, 1, 1, 1)),
                        (5, (3, 2, 2, 2, 2, 2)),
                        (6, (4, 1, 3, 3, 3, 3)),
                    ):
                        ts_d = start_mid + day_off * 86400.0 + 4000.0
                        slots = [{"idle": True, "seconds_left": 0} for _ in range(idle_cnt)] + [
                            {"idle": False, "seconds_left": 600} for _ in range(4 - idle_cnt)
                        ]
                        caps = ["food"] * wasted
                        sid = gs.log_state(
                            gs.GameState(timestamp=ts_d, builder_slots=slots, resources_near_cap=caps, screen_type="city"),
                            db_path=db_path,
                            prune=False,
                        )
                        for j in range(upg_ok):
                            aid = gs.log_action("upgrade", target="Castle", state_id=sid, db_path=db_path, timestamp=ts_d + j)
                            gs.log_outcome(aid, verified=True, seconds_to_result=1.0, notes="verified", db_path=db_path, timestamp=ts_d + j)
                        for j in range(upg_blk):
                            aid = gs.log_action("upgrade", target="Academy", state_id=sid, db_path=db_path, timestamp=ts_d + 20 + j)
                            gs.log_outcome(aid, verified=False, seconds_to_result=1.0, notes="blocked_popup", db_path=db_path, timestamp=ts_d + 20 + j)
                        for j in range(recov):
                            gs.log_action("recover", target="city", state_id=sid, db_path=db_path, timestamp=ts_d + 40 + j)
                        for j in range(4):
                            gs.log_planner_decision("train", reason="ok", confidence=0.8, fallback_used=(j < fb_cnt), state_id=sid, db_path=db_path, timestamp=ts_d + 60 + j)

                    rep = gs.compute_daily_metrics(days=7, now=now, db_path=db_path)
                    self.assertEqual(len(rep["daily"]), 7)
                    self.assertEqual(rep["daily"][-1]["builder_idle_pct"], 100.0)
                    self.assertEqual(rep["daily"][-1]["upgrades_per_day"], 1)
                    self.assertEqual(rep["daily"][-1]["resources_wasted_at_cap"], 3)
                    self.assertEqual(rep["daily"][-1]["blocked_rate"], 75.0)
                    self.assertEqual(rep["daily"][-1]["recoveries_per_day"], 3)
                    self.assertEqual(rep["daily"][-1]["planner_fallback_rate"], 75.0)
                    reg_keys = {r["metric"] for r in rep["regressions"]}
                    self.assertTrue(
                        {"builder_idle_pct", "upgrades_per_day", "resources_wasted_at_cap", "blocked_rate", "recoveries_per_day", "planner_fallback_rate"}.issubset(reg_keys),
                        reg_keys,
                    )


    def test_reliability_config_strips_legacy_mode_keys_and_preserves_settings(self):
        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import reliability as rel

            self.assertFalse(hasattr(rel, "OPERATION_MODES"))
            self.assertFalse(hasattr(rel, "resolve_operation_mode"))
            self.assertFalse(hasattr(rel, "sanitize_operation_mode"))

            with tempfile.TemporaryDirectory() as tmpdir:
                cfg_path = os.path.join(tmpdir, "launcher_config.json")
                with mock.patch.object(rel, "DATA_DIR", tmpdir):
                    # Legacy mode keys in an existing config are silently ignored and stripped on save
                    with open(cfg_path, "w", encoding="utf-8") as f:
                        json.dump(
                            {
                                "mode": "watch",
                                "auto_restore_mode": "away",
                                "auto_mode_switch": True,
                                "server_timezone": "UTC+2",
                                "server_reset_hour": 4,
                                "hourly_action_cap": 25,
                                "stop_on_repeated_failure": True,
                                "max_failed_recoveries": 3,
                            },
                            f,
                        )
                    loaded = app.load_launcher_config(cfg_path)
                    for legacy_key in ("mode", "auto_restore_mode", "auto_mode_switch"):
                        self.assertNotIn(legacy_key, loaded)
                    self.assertEqual(loaded["server_timezone"], "UTC+2")
                    self.assertEqual(loaded["server_reset_hour"], 4)
                    self.assertEqual(loaded["hourly_action_cap"], 0)
                    self.assertEqual(loaded["max_failed_recoveries"], 3)

                    rcfg = rel.read_reliability_config(cfg_path)
                    for legacy_key in ("mode", "auto_restore_mode", "auto_mode_switch"):
                        self.assertNotIn(legacy_key, rcfg)
                    self.assertEqual(rcfg["hourly_action_cap"], 0)

                    rel.update_reliability_config({"hourly_action_cap": 40, "mode": "together"}, cfg_path)
                    with open(cfg_path, "r", encoding="utf-8") as fh:
                        on_disk = json.load(fh)
                    for legacy_key in ("mode", "auto_restore_mode", "auto_mode_switch", "hourly_action_cap"):
                        self.assertNotIn(legacy_key, on_disk)

    def test_watchdogs_bluestacks_registry_backoff_mocked_adb_and_relaunch(self):
        import reliability as rel

        # 1. Registry + known folder detection (portable across POSIX & Windows via ntpath.join)
        reg_exe = rel.find_bluestacks_exe(
            registry_reader=lambda k, v: r"D:\Games\BlueStacks_nxt" if (k == r"SOFTWARE\BlueStacks_nxt" and v == "InstallDir") else None,
            path_exists=lambda path: path == r"D:\Games\BlueStacks_nxt\HD-Player.exe",
            os_name="nt",
        )
        self.assertEqual(reg_exe, r"D:\Games\BlueStacks_nxt\HD-Player.exe")

        folder_exe = rel.find_bluestacks_exe(
            registry_reader=lambda _k, _v: None,
            path_exists=lambda path: path == r"D:\Program Files\BlueStacks_nxt\HD-Player.exe",
            os_name="nt",
        )
        self.assertEqual(folder_exe, r"D:\Program Files\BlueStacks_nxt\HD-Player.exe")

        # 2. BlueStacks watchdog launch, backoff wait & retry limit
        wd = rel.WatchdogManager(adb_connect_port="5555", max_bs_retries=2, bs_backoff_base=10.0)
        popen_calls: list[list[str]] = []
        clock = [1000.0]

        def fake_popen(cmd, **_kw):
            popen_calls.append(cmd)
            return mock.MagicMock()

        ok1, r1 = wd.ensure_bluestacks_running(
            is_running_fn=lambda: False,
            find_exe_fn=lambda: r"C:\Program Files\BlueStacks_nxt\HD-Player.exe",
            popen_fn=fake_popen,
            sleep_fn=lambda _s: None,
            now_fn=lambda: clock[0],
            wait_ready_seconds=0.0,
        )
        self.assertTrue(ok1)
        self.assertEqual(r1, "bluestacks_launched")
        self.assertEqual(len(popen_calls), 1)

        # Backoff blocks immediate retry before next_bs_retry_at (1000 + 10 = 1010)
        clock[0] = 1005.0
        ok_wait, r_wait = wd.ensure_bluestacks_running(
            is_running_fn=lambda: False,
            find_exe_fn=lambda: r"C:\Program Files\BlueStacks_nxt\HD-Player.exe",
            popen_fn=fake_popen,
            sleep_fn=lambda _s: None,
            now_fn=lambda: clock[0],
            wait_ready_seconds=0.0,
        )
        self.assertFalse(ok_wait)
        self.assertEqual(r_wait, "bluestacks_backoff_wait")

        # Advance past backoff -> 2nd launch succeeds; 3rd hits retry limit
        clock[0] = 1015.0
        ok2, r2 = wd.ensure_bluestacks_running(
            is_running_fn=lambda: False,
            find_exe_fn=lambda: r"C:\Program Files\BlueStacks_nxt\HD-Player.exe",
            popen_fn=fake_popen,
            sleep_fn=lambda _s: None,
            now_fn=lambda: clock[0],
            wait_ready_seconds=0.0,
        )
        self.assertTrue(ok2)
        self.assertEqual(r2, "bluestacks_launched")

        clock[0] = 2000.0
        ok_limit, r_limit = wd.ensure_bluestacks_running(
            is_running_fn=lambda: False,
            find_exe_fn=lambda: r"C:\Program Files\BlueStacks_nxt\HD-Player.exe",
            popen_fn=fake_popen,
            sleep_fn=lambda _s: None,
            now_fn=lambda: clock[0],
            wait_ready_seconds=0.0,
        )
        self.assertFalse(ok_limit)
        self.assertEqual(r_limit, "bluestacks_retry_limit_reached")

        # Running resets retry counter
        ok_run, r_run = wd.ensure_bluestacks_running(is_running_fn=lambda: True)
        self.assertTrue(ok_run)
        self.assertEqual(r_run, "running")
        self.assertEqual(wd.bs_retry_count, 0)

        # 3. Mocked ADB reconnect watchdog & game foreground relaunch
        class FakeDevice:
            def __init__(self):
                self.serial = "127.0.0.1:5555"
                self.launched = False
                self.commands = []

            def shell(self, cmd: str) -> str:
                self.commands.append(cmd)
                if cmd == "echo ik_ok":
                    return "ik_ok"
                if "monkey -p com.gtarcade.ioe.global" in cmd:
                    self.launched = True
                    return "Events injected: 1"
                if "mCurrentFocus" in cmd:
                    return (
                        "mCurrentFocus=Window{123 com.gtarcade.ioe.global/MainActivity}"
                        if self.launched
                        else "mCurrentFocus=Window{123 com.android.launcher3/Launcher}"
                    )
                return ""

        client_calls = [0]
        fake_dev = FakeDevice()

        class FakeAdbClient:
            def __init__(self, host="127.0.0.1", port=5037):
                pass

            def devices(self):
                client_calls[0] += 1
                # Empty before adb connect runs, connected afterwards
                return [] if client_calls[0] == 1 else [fake_dev]

        adb_cmds: list[list[str]] = []

        def fake_run(cmd, **_kw):
            adb_cmds.append(cmd)
            return mock.MagicMock(returncode=0, stdout="connected to 127.0.0.1:5555", stderr="")

        dev_out, adb_status = wd.reconnect_adb(
            current_device=None,
            adb_client_cls=FakeAdbClient,
            run_cmd=fake_run,
            adb_exe=r"C:\BS\HD-Adb.exe",
            sleep_fn=lambda _s: None,
            retry_delay=0.0,
        )
        self.assertIs(dev_out, fake_dev)
        self.assertEqual(adb_status, "adb_reconnected")
        self.assertTrue(any("127.0.0.1:5555" in cmd for cmd in adb_cmds))

        fg_ok, fg_status = wd.ensure_game_foreground(fake_dev, sleep_fn=lambda _s: None, relaunch_wait=0.0)
        self.assertTrue(fg_ok)
        self.assertEqual(fg_status, "relaunched")
        self.assertTrue(any("monkey -p com.gtarcade.ioe.global" in c for c in fake_dev.commands))

    def test_daily_scheduler_and_safety_guardrails(self):
        from datetime import datetime, timezone
        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import bot
            import reliability as rel

            # 1. Server reset key respects configurable timezone & reset hour
            with tempfile.TemporaryDirectory() as tmpdir:
                sched_file = os.path.join(tmpdir, "daily_schedule_state.json")
                sched = rel.DailyScheduler(server_tz="UTC+2", reset_hour=4, state_path=sched_file)

                # 2026-12-14 01:30 UTC -> 03:30 UTC+2 -> before 04:00 reset -> logical day 2026-12-13
                t_before = datetime(2026, 12, 14, 1, 30, tzinfo=timezone.utc).timestamp()
                # 2026-12-14 02:30 UTC -> 04:30 UTC+2 -> after 04:00 reset -> logical day 2026-12-14
                t_after = datetime(2026, 12, 14, 2, 30, tzinfo=timezone.utc).timestamp()

                st1 = sched.refresh_schedule(now=t_before)
                self.assertEqual(st1["reset_key"], "2026-12-13")
                self.assertTrue(st1["reset_occurred"])
                self.assertEqual(len(st1["due_tasks"]), len(rel.DEFAULT_DAILY_TASKS))

                sched.mark_all_completed(now=t_before)
                st1_done = sched.refresh_schedule(now=t_before + 60)
                self.assertEqual(st1_done["due_tasks"], [])

                st2 = sched.refresh_schedule(now=t_after)
                self.assertEqual(st2["reset_key"], "2026-12-14")
                self.assertTrue(st2["reset_occurred"])
                self.assertEqual(len(st2["due_tasks"]), len(rel.DEFAULT_DAILY_TASKS))

            # 2. SafetyGuard: unlimited active agent (hourly cap removed = 0), human delays, and hard no-gems rule
            sleeps: list[float] = []
            guard = rel.SafetyGuard(delay_enabled=True, delay_min=0.4, delay_max=0.9)
            self.assertEqual(guard.hourly_action_cap, 0)
            for idx in range(300):
                self.assertTrue(guard.record_action(now=1000.0 + idx))
            can_next, used_cnt, cap_limit = guard.can_perform_action(now=1400.0)
            self.assertTrue(can_next)
            self.assertEqual((used_cnt, cap_limit), (300, 0))

            d_val = guard.human_delay(sleep_fn=sleeps.append)
            self.assertTrue(0.4 <= d_val <= 0.9)
            self.assertEqual(sleeps, [d_val])

            # Hard rule: bot.tap_point & tap_text_ocr block gem/diamond/spend taps
            agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
            agent.screen_w = 1920
            agent.screen_h = 1080
            agent.device = mock.MagicMock()
            agent.safety_guard = rel.SafetyGuard(hourly_action_cap=50, delay_enabled=False)
            agent._last_ocr_items = [
                ("Spend Gems", "Spend 200 Gems", 960, 620),
                ("Confirm", "Confirm", 960, 640),
            ]
            with self.assertLogs("IKAgent", level="WARNING") as cm:
                agent.tap_point(960, 635)
            agent.device.shell.assert_not_called()
            self.assertTrue(any("[SAFETY BLOCKED]" in ln for ln in cm.output))

            blocked_ocr = agent.tap_text_ocr(agent._last_ocr_items, ["Buy with Gems"])
            self.assertFalse(blocked_ocr)
            agent.device.shell.assert_not_called()

    def test_alerts_mocked_http_and_circuit_breaker_stop(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import bot
            import brain_lock
            import reliability as rel

            received_posts: list[tuple[str, dict]] = []

            class AlertWebhookHandler(BaseHTTPRequestHandler):
                def log_message(self, format, *args):
                    return

                def do_POST(self):
                    length = int(self.headers.get("Content-Length", "0"))
                    raw = self.rfile.read(length).decode("utf-8")
                    received_posts.append((self.path, json.loads(raw)))
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(b'{"ok":true}')

            server = HTTPServer(("127.0.0.1", 0), AlertWebhookHandler)
            host, port = server.server_address
            srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
            srv_thread.start()
            try:
                base_url = f"http://{host}:{port}"
                # 1. Mocked HTTP Telegram + Discord alert delivery
                ok_tg, _ = rel.send_telegram_alert(
                    "tok-123",
                    "999",
                    "Stuck alert!",
                    post_fn=lambda _u, body, t: rel._http_post_json(f"{base_url}/bot/tok-123/sendMessage", body, t),
                )
                self.assertTrue(ok_tg)
                ok_dc, _ = rel.send_discord_alert(f"{base_url}/discord/webhook", "Circuit breaker alert!")
                self.assertTrue(ok_dc)
                self.assertEqual(len(received_posts), 2)
                self.assertEqual(received_posts[0][1]["chat_id"], "999")
                self.assertEqual(received_posts[1][1]["content"], "Circuit breaker alert!")

                # 2. Alert triggers inside bot: logged_out + planner_low_confidence + stuck_over_30m
                agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
                agent.screen_w = 1920
                agent.screen_h = 1080
                agent.device = mock.MagicMock()
                agent.device.screencap.return_value = b"png"
                sent_events: list[tuple[str, str, str]] = []

                class StubAlerts:
                    def send_alert(self, key, title, details="", **_kw):
                        sent_events.append((key, title, details))
                        return {"sent": True}

                agent.alert_manager = StubAlerts()
                import numpy as _np
                fake_screen = _np.zeros((1080, 1920, 3), dtype=_np.uint8)
                with mock.patch.object(bot.cv2, "imdecode", return_value=fake_screen), mock.patch.object(
                    agent, "run_ocr", return_value=[("Logged Out", "Logged Out - Session Expired", 960, 540)]
                ):
                    agent.capture_state()
                self.assertTrue(any(ev[0] == "logged_out" for ev in sent_events))

                # Low-confidence planner alert
                import shutil
                with open(os.path.join(app.BASE_DIR, "agent_brain.default.json"), "r", encoding="utf-8") as _bf:
                    agent.brain = json.load(_bf)
                agent.use_ollama_planner = True
                low_dec = {
                    "chosen": "gather",
                    "chosen_type": "world",
                    "chosen_target": "Resource Gathering",
                    "reason": "confidence low",
                    "confidence": 0.0,
                    "fallback_used": True,
                    "fallback_reason": "validation_failed:confidence_below_threshold:0.35",
                }
                with mock.patch.object(bot, "enumerate_legal_actions", return_value=[{"id": "gather", "type": "world", "target": "Resource Gathering"}]), mock.patch.object(
                    bot, "plan_next_action", return_value=low_dec
                ):
                    agent.select_planner_stage_order(None, base_plan=["buildings", "world"])
                self.assertTrue(any(ev[0] == "planner_low_confidence" for ev in sent_events))

                # 3. 'Stop on repeated failure' circuit breaker + 3 recoveries + stuck >30m in bot.run()
                with tempfile.TemporaryDirectory() as tmpdir:
                    cfg_path = os.path.join(tmpdir, "launcher_config.json")
                    tmp_brain = os.path.join(tmpdir, "agent_brain.json")
                    tmp_default = os.path.join(tmpdir, "agent_brain.default.json")
                    tmp_lock = os.path.join(tmpdir, "agent_brain.json.lock")
                    app.save_launcher_config(
                        {
                            "stop_on_repeated_failure": True,
                            "max_failed_recoveries": 3,
                            "stuck_alert_minutes": 30,
                            "hourly_action_cap": 100,
                        },
                        cfg_path,
                    )
                    with mock.patch.object(rel, "DATA_DIR", tmpdir), mock.patch.object(
                        brain_lock, "BRAIN_FILE", tmp_brain
                    ), mock.patch.object(
                        brain_lock, "DEFAULT_BRAIN_FILE", tmp_default
                    ), mock.patch.object(
                        brain_lock, "LOCK_FILE", tmp_lock
                    ):
                        shutil.copyfile(os.path.join(app.BASE_DIR, "agent_brain.default.json"), tmp_default)
                        brain_lock.reset_brain()

                        cb_agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
                        cb_agent.screen_w = 1920
                        cb_agent.screen_h = 1080
                        cb_agent.device = mock.MagicMock()
                        cb_agent.use_ollama_planner = False
                        cb_agent.consecutive_idle_cycles = 0
                        cb_agent.any_template_matched_this_cycle = False
                        cb_agent.alert_manager = StubAlerts()
                        cb_agent.circuit_breaker = rel.CircuitBreaker(enabled=True, max_failed_recoveries=3)
                        cb_agent._last_progress_ts = time.time() - 2000.0  # > 30m stuck
                        cb_agent.daily_scheduler = rel.DailyScheduler(state_path=os.path.join(tmpdir, "daily.json"))
                        cb_agent.daily_scheduler.mark_all_completed()

                        with mock.patch.object(bot, "should_pause_for_human_play", return_value=(False, "human_idle")), mock.patch.object(
                            cb_agent, "ensure_game_foreground", return_value=True
                        ), mock.patch.object(
                            cb_agent, "capture_state", return_value=(fake_screen, [])
                        ), mock.patch.object(
                            cb_agent, "clear_popups"
                        ), mock.patch.object(
                            cb_agent, "select_planner_stage_order", return_value=([], None)
                        ), mock.patch.object(
                            cb_agent, "recover_to_city", return_value=False
                        ) as m_rec, mock.patch("time.sleep"):
                            cb_agent.run()

                        self.assertTrue(cb_agent._stopped_by_circuit_breaker)
                        self.assertEqual(m_rec.call_count, 3)
                        keys_fired = [k for k, _, _ in sent_events]
                        self.assertIn("stuck_over_30m", keys_fired)
                        self.assertIn("consecutive_recoveries_3", keys_fired)
                        self.assertIn("circuit_breaker_stopped", keys_fired)
            finally:
                server.shutdown()
                server.server_close()


    def test_release_v110_spec_workflow_and_versions(self):
        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import bot

            self.assertEqual(app.APP_VERSION, "1.1.1")
            self.assertEqual(bot.APP_VERSION, "1.1.1")

        with open(os.path.join(app.BASE_DIR, "package.json"), "r", encoding="utf-8") as f:
            pkg = json.load(f)
        self.assertEqual(pkg["version"], "1.1.1")
        self.assertIn("discover", pkg["scripts"]["lint"])

        with open(os.path.join(app.BASE_DIR, "installer", "IK-Agent-Setup.iss"), "r", encoding="utf-8") as f:
            iss = f.read()
        self.assertIn('#define AppVersion "1.1.1"', iss)

        with open(os.path.join(app.BASE_DIR, "IK-Agent.spec"), "r", encoding="utf-8") as f:
            spec_txt = f.read()
        for mod_file in ("game_state.py", "data_store.py", "planner.py", "memory.py", "reliability.py"):
            self.assertIn(f'("{mod_file}", ".")', spec_txt)
        self.assertIn('"sqlite3"', spec_txt)
        self.assertNotIn("test_agent.py", spec_txt)

        with open(os.path.join(app.BASE_DIR, ".github", "workflows", "release-windows.yml"), "r", encoding="utf-8") as f:
            wf_txt = f.read()
        self.assertIn('unittest discover -p "test_*.py"', wf_txt)
        for staged in ("game_state.py", "data_store.py", "planner.py", "memory.py", "reliability.py"):
            self.assertIn(f'"{staged}"', wf_txt)
        self.assertIn("1.1.1", wf_txt)

    def test_legacy_removed_keys_stripped_from_launcher_config_on_load_and_save(self):
        removed_keys = (
            "github_sync_enabled",
            "github_repo",
            "github_branch",
            "github_token",
            "knowledge_capture",
            "privacy_acknowledged",
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = os.path.join(tmpdir, "launcher_config.json")
            with open(cfg_path, "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "adb_port": "5555",
                        "knowledge_capture": True,
                        "privacy_acknowledged": True,
                        "github_sync_enabled": True,
                        "github_repo": "owner/private-repo",
                        "github_branch": "knowledge",
                        "github_token": "ghp_oldsecrettoken1234567890",
                    },
                    fh,
                )

            loaded = app.load_launcher_config(cfg_path)
            self.assertEqual(loaded["adb_port"], "5555")
            for k in removed_keys:
                self.assertNotIn(k, loaded)

            with open(cfg_path, "r", encoding="utf-8") as fh:
                on_disk_after_load = json.load(fh)
            for k in removed_keys:
                self.assertNotIn(k, on_disk_after_load)

            # Even if stale keys are passed into save_launcher_config, they are stripped before write
            self.assertTrue(
                app.save_launcher_config(
                    {
                        "adb_port": "5565",
                        "knowledge_capture": True,
                        "privacy_acknowledged": True,
                        "github_sync_enabled": True,
                        "github_repo": "owner/private-repo",
                        "github_branch": "knowledge",
                        "github_token": "ghp_shouldneverbesaved123456",
                    },
                    cfg_path,
                )
            )
            with open(cfg_path, "r", encoding="utf-8") as fh:
                on_disk_after_save = json.load(fh)
            self.assertEqual(on_disk_after_save["adb_port"], "5565")
            for k in removed_keys:
                self.assertNotIn(k, on_disk_after_save)

    def test_launcher_defaults_and_export_diagnostics_redacted(self):
        import zipfile
        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import knowledge_capture as kc
            import game_state as gs

            self.assertFalse(hasattr(kc, "read_knowledge_prefs"))
            with tempfile.TemporaryDirectory() as tmpdir:
                missing_cfg = os.path.join(tmpdir, "nonexistent_config.json")
                defaults = app.load_launcher_config(missing_cfg)
                for old_k in (
                    "github_sync_enabled",
                    "github_repo",
                    "github_branch",
                    "github_token",
                    "knowledge_capture",
                    "privacy_acknowledged",
                ):
                    self.assertNotIn(old_k, defaults)

                cfg_path = os.path.join(tmpdir, "launcher_config.json")
                app.save_launcher_config(
                    {
                        "github_sync_enabled": True,
                        "github_token": "ghp_supersecretoldtoken123456",
                        "knowledge_capture": True,
                        "privacy_acknowledged": True,
                        "telegram_enabled": True,
                        "telegram_bot_token": "123456:ABC-DEF_secret_bot_token",
                        "telegram_chat_id": "999888",
                        "discord_enabled": True,
                        "discord_webhook_url": "https://discord.com/api/webhooks/111222/secretwebhook",
                    },
                    cfg_path,
                )
                import data_store as _ds

                today_debug = _ds.get_debug_log_path(data_dir=tmpdir)
                today_diary = _ds.get_diary_log_path(data_dir=tmpdir)
                os.makedirs(os.path.dirname(today_debug), exist_ok=True)
                with open(today_debug, "w", encoding="utf-8") as f:
                    f.write("2026-12-14 18:10:00 [INFO] Testing ghp_inlineTokenSecret12345678\n")
                    f.write("2026-12-14 18:10:01 [INFO] POST https://discord.com/api/webhooks/555/mysecret\n")
                with open(today_diary, "w", encoding="utf-8") as f:
                    f.write("18:10 Bot started\n")
                with open(os.path.join(tmpdir, "teach_agent.log"), "w", encoding="utf-8") as f:
                    f.write("2026-12-14 18:10:02 [INFO] Learner Authorization: Bearer supersecretbearer\n")

                # Add screenshot & archive files that MUST be excluded from diagnostics zip
                dbg_dir = os.path.join(tmpdir, "debug_captures")
                kb_dir = os.path.join(tmpdir, "knowledge_base")
                arch_dir = os.path.join(tmpdir, "archive")
                os.makedirs(dbg_dir, exist_ok=True)
                os.makedirs(kb_dir, exist_ok=True)
                os.makedirs(arch_dir, exist_ok=True)
                with open(os.path.join(dbg_dir, "secret_screen.png"), "wb") as f:
                    f.write(b"PNG_FAKE")
                with open(os.path.join(kb_dir, "crop.png"), "wb") as f:
                    f.write(b"PNG_FAKE")
                with open(os.path.join(arch_dir, "2026-01-01.zip"), "wb") as f:
                    f.write(b"PK_FAKE")

                db_path = os.path.join(tmpdir, "game_state.db")
                gs.log_state(gs.GameState(screen_type='city'), db_path=db_path)
                out_zip = os.path.join(tmpdir, "exported_diag.zip")
                ok, res_path, info = app.export_diagnostics_zip(
                    output_path=out_zip,
                    data_dir=tmpdir,
                    db_path=db_path,
                    config_path=cfg_path,
                    brain_data={"building_scores": {"Castle": 10.0}},
                )
                self.assertTrue(ok, res_path)
                self.assertTrue(os.path.exists(out_zip))

                today_debug_arc = f"logs/{os.path.basename(today_debug)}"
                today_diary_arc = f"logs/{os.path.basename(today_diary)}"
                with zipfile.ZipFile(out_zip, "r") as zf:
                    names = zf.namelist()
                    self.assertIn("manifest.json", names)
                    self.assertIn("config/launcher_config_redacted.json", names)
                    self.assertIn("metrics/metrics_7d.json", names)
                    self.assertIn("brain/agent_brain.json", names)
                    self.assertIn(today_debug_arc, names)
                    self.assertIn(today_diary_arc, names)
                    self.assertIn("logs/teach_agent.log", names)
                    self.assertFalse(any(n.lower().endswith((".png", ".jpg", ".jpeg", ".bmp", ".webp")) for n in names))
                    self.assertFalse(any("debug_captures" in n or "knowledge_base" in n or "archive" in n for n in names))

                    manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
                    self.assertEqual(manifest["app_version"], "1.1.1")
                    self.assertIn("archive", manifest["excluded"])

                    red_cfg = json.loads(zf.read("config/launcher_config_redacted.json").decode("utf-8"))
                    for old_k in (
                        "github_sync_enabled",
                        "github_repo",
                        "github_branch",
                        "github_token",
                        "knowledge_capture",
                        "privacy_acknowledged",
                    ):
                        self.assertNotIn(old_k, red_cfg)
                    self.assertEqual(red_cfg["telegram_bot_token"], "[REDACTED]")
                    self.assertEqual(red_cfg["telegram_chat_id"], "[REDACTED]")
                    self.assertEqual(red_cfg["discord_webhook_url"], "[REDACTED]")

                    ik_log_txt = zf.read(today_debug_arc).decode("utf-8")
                    self.assertNotIn("ghp_inlineTokenSecret12345678", ik_log_txt)
                    self.assertNotIn("555/mysecret", ik_log_txt)
                    self.assertIn("[REDACTED", ik_log_txt)

                    teach_log_txt = zf.read("logs/teach_agent.log").decode("utf-8")
                    self.assertNotIn("supersecretbearer", teach_log_txt)
                    self.assertIn("[REDACTED]", teach_log_txt)

# --- Strict Constraints Static Audit ---


class TestStrictConstraints(unittest.TestCase):
    def test_no_direct_open_or_json_dump_of_agent_brain_in_app_py(self):
        with open(os.path.join(app.BASE_DIR, "app.py"), "r", encoding="utf-8") as f:
            source = f.read()

        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                # Must never call json.dump anywhere in app.py
                if isinstance(node.func, ast.Attribute) and node.func.attr == "dump":
                    self.fail("app.py must not call json.dump directly")
                # Every open() call must NOT reference brain paths
                if isinstance(node.func, ast.Name) and node.func.id == "open":
                    src_seg = ast.get_source_segment(source, node) or ""
                    self.assertNotIn("brain", src_seg.lower(), f"Direct open() on brain file found: {src_seg}")

        # Verify required preserved symbols exist
        for symbol in (
            "VENV_PYTHON",
            "VENV_PYTHONW",
            "CREATE_NO_WINDOW",
            "ensure_environment_ready",
            "try_auto_connect_adb",
            "reset_brain",
            "load_brain",
        ):
            self.assertIn(symbol, source)

    def test_load_brain_safe_uses_brain_lock_subprocess_fallback(self):
        fake_payload = {"stats": {"cycles": 7}, "building_scores": {"Castle": 10.0}, "task_scores": {}}
        fake_res = subprocess.CompletedProcess(
            args=[], returncode=0, stdout=json.dumps(fake_payload) + "\n", stderr=""
        )
        with mock.patch("os.path.exists", return_value=True), mock.patch(
            "subprocess.run", return_value=fake_res
        ) as mock_run:
            # Force ImportError on brain_lock if psutil isn't installed; otherwise also test fallback
            with mock.patch.dict(sys.modules, {"brain_lock": None}):
                result = app.load_brain_safe()
        self.assertEqual(result, fake_payload)
        called_cmd = mock_run.call_args[0][0]
        self.assertEqual(called_cmd[0], app.VENV_PYTHON)
        self.assertIn("from brain_lock import load_brain", called_cmd[2])


# --- End-to-End Headless Dashboard Journey Tests ---


class TestDashboardJourneys(unittest.TestCase):
    def setUp(self):
        self._cfg_tmpdir = tempfile.TemporaryDirectory()
        self._tmp_cfg = os.path.join(self._cfg_tmpdir.name, "launcher_config.json")
        self.fake_tk, self.fake_ttk, self.fake_msgbox = _make_fake_tk_modules()
        self.patchers = [
            mock.patch.object(app, "LAUNCHER_CONFIG", self._tmp_cfg),
            mock.patch.object(
                app,
                "load_launcher_config",
                return_value={
                    "adb_port": "5555",
                    "use_vision": True,
                    "vision_model": "moondream",
                    "autoscroll": True,
                },
            ),
            mock.patch.object(app, "save_launcher_config", return_value=True),
            mock.patch.object(app, "tk", self.fake_tk),
            mock.patch.object(app, "ttk", self.fake_ttk),
            mock.patch.object(app, "messagebox", self.fake_msgbox),
            mock.patch.object(app, "ensure_environment_ready", return_value=app.VENV_PYTHON),
            mock.patch.object(app, "try_auto_connect_adb", return_value="connected to 127.0.0.1:5555"),
            mock.patch.object(app, "load_brain_safe", return_value=self._sample_brain()),
        ]
        for p in self.patchers:
            p.start()

    def tearDown(self):
        for p in reversed(self.patchers):
            p.stop()
        self._cfg_tmpdir.cleanup()

    def _sample_brain(self):
        with open(os.path.join(app.BASE_DIR, "agent_brain.default.json"), "r", encoding="utf-8") as f:
            data = json.load(f)
        now = time.time()
        data["stats"]["cycles"] = 42
        data["stats"]["upgrades_started"] = 12
        data["stats"]["healing_cycles"] = 5
        data["prerequisites"]["Castle"] = ["Wall"]
        data["active_timers"]["Academy"] = {
            "started_at": now - 1800,
            "ends_at": now + 1800,
            "duration": 3600,
        }
        data["learned_events"] = [
            {"name": "Wall", "kind": "building", "note": "Needed by Castle (+2.5)", "ts": now - 60},
            {"name": "Train Troops", "kind": "task", "note": "Learned from your play (+1.0)", "ts": now - 30},
        ]
        return data

    def test_full_dashboard_lifecycle_stats_priorities_logs_and_controls(self):
        root = _FakeRoot()
        dash = app.IKAgentDashboard(root)

        # Allow daemon bootstrap thread to complete
        time.sleep(0.15)

        # 0. Verify merged Start/Stop Bot toggle button, aligned widths, non-overlapping sliding toggle, and centered window
        self.assertFalse(hasattr(dash, "btn_stop_bot"))
        self.assertEqual(dash.btn_start_bot.cget("text"), "▶  Start Bot")
        self.assertLessEqual(abs(dash.btn_start_bot._width - dash.btn_learner._width), 1)
        self.assertGreaterEqual(dash.view_toggle._width, 200)
        self.assertIn("+", root.config.get("geometry", ""))

        # 1. Verify stats strip populated from brain_lock snapshot
        self.assertEqual(dash.stat_vars["cycles"].get(), "42")
        self.assertEqual(dash.stat_vars["upgrades_started"].get(), "12")
        self.assertEqual(dash.stat_vars["healing_cycles"].get(), "5")

        # 2. Verify Progress Log toggle label, headings, fixed #1-#22 merged order, and bottom Recently Learned
        self.assertEqual(dash.view_toggle._right_label, "Progress Log")
        self.assertFalse(hasattr(dash, "chk_vision"))
        self.assertFalse(hasattr(dash, "btn_tab_buildings"))
        self.assertFalse(hasattr(dash, "btn_tab_tasks"))
        self.assertFalse(hasattr(dash, "entry_priority_search"))
        self.assertFalse(hasattr(dash, "btn_sort_priority"))

        self.assertEqual(dash.priority_tree.headings["name"]["text"], "Building / Task")
        self.assertEqual(dash.priority_tree.headings["score"]["text"], "Timer")
        self.assertEqual(dash.priority_tree.headings["meter"]["text"], "Progress")
        self.assertEqual(dash.priority_tree.headings["status"]["text"], "Status / Cooldown")

        children = dash.priority_tree.get_children()
        # 15 buildings + 7 tasks + 2 merged learned events = 24 rows (no Recently Learned divider row)
        self.assertEqual(len(children), 24)
        for cid in children:
            vals = dash.priority_tree.item(cid, "values")
            self.assertNotIn("Recently Learned", str(vals[1]))

        # Row #1 is Academy (active timer floats to top and is dynamically numbered #1!)
        first_vals = dash.priority_tree.item(children[0], "values")
        self.assertEqual(first_vals[0], "#1")
        self.assertEqual(first_vals[1], "Academy")
        self.assertIn("%", first_vals[3])
        self.assertTrue(first_vals[4].startswith("Upgrading · Done "))

        # Row #2 is Castle (first idle building follows active rows in canonical order)
        second_vals = dash.priority_tree.item(children[1], "values")
        self.assertEqual(second_vals[0], "#2")
        self.assertEqual(second_vals[1], "Castle")
        self.assertEqual(second_vals[4], "Needs Wall")

        # Row #16 is the first merged task (Alliance Help)
        task1_vals = dash.priority_tree.item(children[15], "values")
        self.assertEqual(task1_vals[0], "#16")
        self.assertEqual(task1_vals[1], "Alliance Help")

        # Last rows continue numbering (#23, #24) with guaranteed unique names (never duplicating Wall or Train Troops)
        all_rendered_names = [
            str(dash.priority_tree.item(cid, "values")[1]).replace("  NEW", "").strip().lower()
            for cid in children
        ]
        self.assertEqual(len(all_rendered_names), len(set(all_rendered_names)))

        learned1_vals = dash.priority_tree.item(children[-2], "values")
        self.assertEqual(learned1_vals[0], "#23")
        self.assertEqual(learned1_vals[1], "Wall-2  NEW")
        self.assertEqual(learned1_vals[3], "Learned")
        learned2_vals = dash.priority_tree.item(children[-1], "values")
        self.assertEqual(learned2_vals[0], "#24")
        self.assertEqual(learned2_vals[1], "Train Troops-2  NEW")

        # Select Castle row (#2) -> detail footer updates with prerequisites
        dash.priority_tree.selection_set(children[1])
        dash._on_priority_row_selected()
        self.assertIn("Prereqs: Wall", dash.priority_detail_var.get())

        # Switch between Live Logs and Progress Log via sliding switcher
        self.assertEqual(dash._active_view, "logs")
        dash.switch_main_view("priority")
        self.assertEqual(dash._active_view, "priority")
        dash.switch_main_view("logs")
        self.assertEqual(dash._active_view, "logs")

        # 3. Verify Bot start/stop launches Bot + Learner together and stops both cleanly
        fake_bot_proc = mock.MagicMock()
        fake_bot_proc.pid = 4321
        fake_bot_proc.poll.return_value = None
        fake_auto_learner = mock.MagicMock()
        fake_auto_learner.pid = 4322
        fake_auto_learner.poll.return_value = None

        with mock.patch("subprocess.Popen", side_effect=[fake_bot_proc, fake_auto_learner]) as mock_popen:
            dash.toggle_bot()
            time.sleep(0.1)
            self.assertIs(dash.bot_proc, fake_bot_proc)
            self.assertIs(dash.teach_proc, fake_auto_learner)
            self.assertTrue(dash._learner_started_by_bot)
            self.assertEqual(dash.btn_start_bot.cget("text"), "■  Stop Bot")
            self.assertEqual(dash.btn_start_bot._bg, app.THEME["red"])
            bot_cmd = mock_popen.call_args_list[0][0][0]
            learner_cmd = mock_popen.call_args_list[1][0][0]
            self.assertIn(app.BOT_SCRIPT, bot_cmd)
            self.assertIn("--vision-model", bot_cmd)
            self.assertIn("moondream", bot_cmd)
            self.assertIn(app.TEACH_SCRIPT, learner_cmd)

            dash.toggle_bot()
            fake_bot_proc.terminate.assert_called_once()
            fake_auto_learner.terminate.assert_called_once()
            self.assertIsNone(dash.bot_proc)
            self.assertIsNone(dash.teach_proc)
            self.assertEqual(dash.btn_start_bot.cget("text"), "▶  Start Bot")
            self.assertEqual(dash.btn_start_bot._bg, app.THEME["green"])
            self.assertEqual(dash.status_badge.config.get("text"), "OFFLINE")
            self.assertEqual(dash.status_badge.config.get("fg"), app.THEME["danger"])

        fake_teach_proc = mock.MagicMock()
        fake_teach_proc.pid = 9876
        fake_teach_proc.poll.return_value = None
        with mock.patch("subprocess.Popen", return_value=fake_teach_proc) as mock_popen:
            dash.toggle_learner()
            self.assertIs(dash.teach_proc, fake_teach_proc)
            self.assertIn(app.TEACH_SCRIPT, mock_popen.call_args[0][0])
            dash.toggle_learner()
            fake_teach_proc.terminate.assert_called_once()
            self.assertIsNone(dash.teach_proc)

        # 4. Verify Reset Brain red trash icon & invokes backup + reset_brain() via subprocess
        self.assertEqual(dash.btn_reset_brain._icon, "trash")
        self.assertEqual(dash.btn_reset_brain._icon_color, "#EF4444")
        fake_reset_res = mock.MagicMock(stdout="brain_20261215_000000_before-reset.json\n", stderr="", returncode=0)
        with mock.patch("subprocess.run", return_value=fake_reset_res) as mock_run:
            dash.reset_brain_clicked()
            time.sleep(0.1)
            reset_cmd = mock_run.call_args[0][0]
            self.assertIn("snapshot_brain_version(label='before-reset')", reset_cmd[2])
            self.assertIn("reset_brain()", reset_cmd[2])

        # 4b. Verify ADB button automatically matches startup connected log, keeps equal width with ADB Port box, resets on port edit/failure, and reconnects on click
        expected_right_w = dash._adb_port_box.cget("width")
        self.assertEqual(dash.btn_connect_adb.cget("text"), "✓  ADB Connected")
        self.assertEqual(dash.btn_connect_adb._width, expected_right_w)
        dash.adb_port_var.set("5565")
        self.assertEqual(dash.btn_connect_adb.cget("text"), "Connect BlueStacks ADB")
        self.assertEqual(dash.btn_connect_adb._width, expected_right_w)
        dash.connect_adb_clicked()
        time.sleep(0.1)
        self.assertEqual(dash.btn_connect_adb.cget("text"), "✓  ADB Connected")
        self.assertEqual(dash.btn_connect_adb._width, expected_right_w)
        dash._apply_adb_feedback("cannot connect to 127.0.0.1:5565: refused")
        self.assertEqual(dash.btn_connect_adb.cget("text"), "Connect BlueStacks ADB")

        # 5. Verify Log filtering, Error Code Reference visibility/non-overlap, source switching, and truncation recovery
        self.assertFalse(getattr(dash._error_guide_frame, "packed", True))
        dash.append_log("2026-12-16 23:00:56 [WARNING] Farming Bot exited with code 1.", source="bot")
        dash.append_log("2026-12-13 06:00:00 [ERROR] Sample error: WinError 10061", source="bot")
        dash._switch_log_level("error")
        self.assertIn("Sample error", dash.log_box.content)
        self.assertTrue(dash._error_guide_frame.packed)
        self.assertEqual(dash._error_guide_frame.pack_kwargs.get("side"), self.fake_tk.RIGHT)
        self.assertIs(dash._error_guide_frame.pack_kwargs.get("before"), dash._log_console_wrap)
        self.assertIn("Code 1: Bot / Startup Error", dash.error_guide_box.content)
        self.assertIn("[IN LOG]", dash.error_guide_box.content)
        dash._switch_log_source("learner")
        dash.append_log("2026-12-13 06:01:00 [LEARNED BUILDING] 'Wall' -> Priority: 9.5", source="learner")
        dash._switch_log_source("all")
        dash.append_log(
            "2026-12-16 01:55:00 [WARNING] [OLLAMA WATCHDOG] No active task performing on 'missions:alliance' for 60s — returning to City home screen.",
            source="bot",
        )
        dash._switch_log_level("recovery")
        self.assertIn("recovery", dash._level_buttons)
        self.assertEqual(dash._level_buttons["recovery"].cget("text"), "Freeze/Home")
        self.assertIn("[OLLAMA WATCHDOG]", dash.log_box.content)
        self.assertNotIn("Sample error", dash.log_box.content)
        self.assertFalse(dash._error_guide_frame.packed)
        dash._switch_log_level("all")
        self.assertFalse(dash._error_guide_frame.packed)
        self.assertIn("LEARNED BUILDING", dash.log_box.content)

        with tempfile.NamedTemporaryFile("w+", delete=False, encoding="utf-8") as tmp:
            tmp.write("2026-12-13 06:02:00 [INFO] Line one\n")
            tmp_path = tmp.name
        try:
            dash.log_pos = 0
            dash._switch_log_source("bot")
            dash._tail_log_file(tmp_path, "log_pos", source="bot")
            self.assertIn("Line one", dash.log_box.content)
            # Truncate file shorter than log_pos and write new line
            with open(tmp_path, "w", encoding="utf-8") as f:
                f.write("2026-12-13 06:03:00 [INFO] Rotated\n")
            dash._tail_log_file(tmp_path, "log_pos", source="bot")
            self.assertIn("Rotated", dash.log_box.content)
        finally:
            os.unlink(tmp_path)

        # 6. Verify Ollama Vision Eyes auto-detection, green tick when running, red cross when not working, and ollama pull download
        self.assertGreaterEqual(len(app.VISION_MODELS), 8)
        self.assertEqual(
            app.match_installed_vision_models(
                ["moondream:latest", "llava:latest", "qwen2.5vl:3b-q4_K_M", "unrelated:1b"]
            ),
            {"moondream", "llava:7b", "qwen2.5vl:3b"},
        )

        # Offline / not working -> red cross (✕) clickable to retry
        dash._apply_ollama_vision_state(False, set())
        self.assertEqual(dash.btn_download_vision.cget("text"), "✕")
        self.assertEqual(dash.btn_download_vision.cget("fg"), "#EF4444")
        self.assertEqual(dash.btn_download_vision.cget("state"), "normal")

        # Online with a downloaded model -> auto-selects it and shows green tick (✓)
        dash._apply_ollama_vision_state(True, {"llava:7b"}, auto_select=True)
        self.assertEqual(dash.vision_model_var.get(), "llava:7b")
        self.assertEqual(dash.btn_download_vision.cget("text"), "✓")
        self.assertEqual(dash.btn_download_vision.cget("fg"), "#22C55E")
        self.assertEqual(dash.btn_download_vision.cget("disabledforeground"), "#22C55E")

        # Switching to a non-downloaded model while Ollama is online -> download arrow (⬇)
        dash.select_vision_model("qwen2.5vl:7b")
        self.assertEqual(dash.vision_model_var.get(), "qwen2.5vl:7b")
        self.assertIn("16GB RAM", dash.vision_display_var.get())
        self.assertEqual(dash.btn_download_vision.cget("text"), "⬇")

        # Failed pull -> red cross (✕)
        fake_fail = mock.MagicMock()
        fake_fail.stdout = iter(["error: connection refused\n"])
        fake_fail.wait.return_value = 1
        with mock.patch("subprocess.Popen", return_value=fake_fail):
            dash.download_vision_model("qwen2.5vl:7b")
            time.sleep(0.1)
            self.assertEqual(dash.btn_download_vision.cget("text"), "✕")
            self.assertEqual(dash.btn_download_vision.cget("fg"), "#EF4444")

        # Successful pull -> green tick (✓)
        fake_pull = mock.MagicMock()
        fake_pull.stdout = iter(["pulling manifest\n", "success\n"])
        fake_pull.wait.return_value = 0
        with mock.patch("subprocess.Popen", return_value=fake_pull) as mock_pull:
            dash.download_vision_model("qwen2.5vl:7b")
            time.sleep(0.1)
            self.assertEqual(mock_pull.call_args[0][0], ["ollama", "pull", "qwen2.5vl:7b"])
            self.assertIn("qwen2.5vl:7b", dash._downloaded_vision_models)
            self.assertEqual(dash.btn_download_vision.cget("text"), "✓")
            self.assertEqual(dash.btn_download_vision.cget("fg"), "#22C55E")

        # 7. Verify Setup & Diagnostics modal and Always-On Reliability & Alerts modal open cleanly
        with mock.patch.object(app, "check_ollama_status", return_value=(True, "Ollama online · 'moondream' installed")):
            dash.open_setup_modal()
            self.assertIsNotNone(dash._setup_win)

        for removed_tools_attr in (
            "btn_agent_tools",
            "open_agent_tools_panel",
            "open_shadow_panel",
            "open_playbook_panel",
            "open_metrics_panel",
            "rollback_selected_brain",
            "mode_var",
            "auto_mode_switch_var",
        ):
            self.assertFalse(hasattr(dash, removed_tools_attr), f"Removed Tools attribute still present: {removed_tools_attr}")

        dash.open_reliability_panel()
        self.assertIsNotNone(dash._reliability_win)

        # 7e. Verify removed Privacy controls stay absent & Export Diagnostics works
        for removed_attr in (
            "btn_privacy",
            "_privacy_win",
            "open_privacy_panel",
            "accept_privacy_preferences",
            "_build_header_info_button",
            "privacy_acknowledged_var",
            "knowledge_capture_var",
            "github_sync_var",
            "github_repo_var",
            "github_branch_var",
            "github_token_var",
        ):
            self.assertFalse(hasattr(dash, removed_attr), f"Removed attribute still present: {removed_attr}")
        with tempfile.TemporaryDirectory() as zdir:
            zout = os.path.join(zdir, "diag_test.zip")
            ok_z, path_z, info_z = dash.export_diagnostics_clicked(output_path=zout)
            self.assertTrue(ok_z, path_z)
            self.assertTrue(os.path.exists(zout))
            self.assertIn("manifest.json", info_z["files"])

        # 8. Clean shutdown persists preferences safely
        with tempfile.TemporaryDirectory() as tmpdir:
            with mock.patch.object(app, "LAUNCHER_CONFIG", os.path.join(tmpdir, "launcher_config.json")):
                dash.on_close()
        self.assertTrue(root.destroyed)




    def test_ollama_download_utf8_spinner_bytes_no_charmap_error(self):
        import io
        root = _FakeRoot()
        dash = app.IKAgentDashboard(root)
        time.sleep(0.1)
        raw_bytes = b"pulling manifest\r\npulling layers \xe2\xa0\x8f 42%\r\nsuccess\r\n"

        class _FakePopen:
            def __init__(self, *args, **kwargs):
                self.kwargs = kwargs
                self.stdout = io.TextIOWrapper(
                    io.BytesIO(raw_bytes),
                    encoding=kwargs.get("encoding", "cp1252"),
                    errors=kwargs.get("errors", "strict"),
                )

            def wait(self):
                return 0

        with mock.patch("subprocess.Popen", side_effect=_FakePopen) as m_popen:
            dash.download_vision_model("qwen2.5vl:3b")
            deadline = time.time() + 2.0
            while "qwen2.5vl:3b" in dash._downloading_vision_models and time.time() < deadline:
                time.sleep(0.02)

        self.assertIn("qwen2.5vl:3b", dash._downloaded_vision_models)
        self.assertEqual(m_popen.call_args.kwargs.get("encoding"), "utf-8")
        self.assertEqual(m_popen.call_args.kwargs.get("errors"), "replace")

    def test_format_ollama_pull_progress_line_horizontal_and_clean(self):
        pct_line = app.format_ollama_pull_progress_line(
            "Moondream",
            "moondream",
            "\x1b[?25lpulling 62fbfd9ed093 \u280f 50% 850 MB/1.7 GB 14 MB/s\r\n",
            bar_width=16,
        )
        self.assertIsNotNone(pct_line)
        assert pct_line is not None
        self.assertNotIn("\n", pct_line)
        self.assertNotIn("\r", pct_line)
        self.assertIn("[████████░░░░░░░░]", pct_line)
        self.assertIn("50%", pct_line)
        self.assertIn("850 MB/1.7 GB", pct_line)
        self.assertIn("14 MB/s", pct_line)

        manifest_line = app.format_ollama_pull_progress_line("Moondream", "moondream", "pulling manifest")
        self.assertIsNotNone(manifest_line)
        self.assertIn("pulling manifest", manifest_line)

        err_line = app.format_ollama_pull_progress_line("Moondream", "moondream", "Error: pull model manifest: file does not exist")
        self.assertTrue(err_line.startswith("[ERROR]"))
        self.assertIsNone(app.format_ollama_pull_progress_line("Moondream", "moondream", "   \x1b[0m  "))

    def test_ollama_download_updates_single_horizontal_line_in_place(self):
        import io
        root = _FakeRoot()
        dash = app.IKAgentDashboard(root)
        time.sleep(0.1)
        dash.clear_logs()

        raw_bytes = (
            b"pulling manifest\r"
            b"pulling abc123 \xe2\xa0\x8b 15% 250 MB/1.7 GB\r"
            b"pulling abc123 \xe2\xa0\x99 50% 850 MB/1.7 GB\r"
            b"pulling abc123 \xe2\xa0\xb9 85% 1.4 GB/1.7 GB\r"
            b"verifying sha256 digest\r"
            b"success\r\n"
        )

        class _FakePopen:
            def __init__(self, *args, **kwargs):
                self.stdout = io.TextIOWrapper(
                    io.BytesIO(raw_bytes),
                    encoding=kwargs.get("encoding", "utf-8"),
                    errors=kwargs.get("errors", "replace"),
                )

            def wait(self):
                return 0

        with mock.patch("subprocess.Popen", side_effect=_FakePopen):
            dash.download_vision_model("moondream")
            deadline = time.time() + 2.0
            while "moondream" in dash._downloading_vision_models and time.time() < deadline:
                time.sleep(0.02)

        ollama_lines = [txt for txt, _ in dash._log_buffers["bot"] if "[OLLAMA]" in txt]
        self.assertEqual(len(ollama_lines), 1, f"Expected 1 single horizontal line, got: {ollama_lines}")
        self.assertIn("Ready: Moondream (moondream)", ollama_lines[0])
        self.assertIn("100%", ollama_lines[0])
        self.assertNotIn("\n", ollama_lines[0])

    def test_header_without_privacy_button_no_first_launch_popup_and_geometry(self):
        opened_popups = []
        orig_toplevel = app.tk.Toplevel

        def _spy_toplevel(*args, **kwargs):
            win = orig_toplevel(*args, **kwargs)
            opened_popups.append(win)
            return win

        with tempfile.TemporaryDirectory() as tmpdir:
            missing_cfg = os.path.join(tmpdir, "launcher_config.json")
            with mock.patch.object(app, "LAUNCHER_CONFIG", missing_cfg), mock.patch.object(
                app.tk, "Toplevel", side_effect=_spy_toplevel
            ), mock.patch.object(
                app, "ensure_environment_ready", return_value=None
            ) as mock_env, mock.patch.object(
                app, "try_auto_connect_adb", return_value="Connected to 127.0.0.1:5555"
            ):
                root = _FakeRoot()
                dash = app.IKAgentDashboard(root)
                deadline = time.time() + 2.0
                while not dash._env_ready and time.time() < deadline:
                    time.sleep(0.02)
                time.sleep(0.05)

                mock_env.assert_called_once()
                # (b) Header builds cleanly without btn_privacy and keeps balanced badge
                self.assertFalse(hasattr(dash, "btn_privacy"))
                self.assertFalse(hasattr(dash, "_build_header_info_button"))
                self.assertFalse(hasattr(dash, "open_privacy_panel"))
                self.assertTrue(hasattr(dash, "status_badge"))
                # (c) No popup opens on first launch after environment check completes
                self.assertEqual(opened_popups, [], "No popup should open on first launch")

                # Setup/Diagnostics window omits Photo Crop toggle & Privacy row, keeps others intact
                with mock.patch.object(app, "check_ollama_status", return_value=(True, "Ollama online")):
                    dash.open_setup_modal()
                self.assertIsNotNone(dash._setup_win)

                def _collect_texts(widget):
                    out = []
                    txt = getattr(widget, "config", {}).get("text")
                    if isinstance(txt, str):
                        out.append(txt)
                    tv = getattr(widget, "config", {}).get("textvariable")
                    if tv is not None and hasattr(tv, "get"):
                        out.append(str(tv.get()))
                    for ch in getattr(widget, "children", []):
                        out.extend(_collect_texts(ch))
                    return out

                setup_texts = "\n".join(_collect_texts(dash._setup_win))
                self.assertNotIn("Photo Crop", setup_texts)
                self.assertNotIn("Review Privacy", setup_texts)
                self.assertNotIn("Privacy", setup_texts)
                self.assertIn("Python Virtual Environment", setup_texts)
                self.assertIn("Always-On Mode, Watchdogs & Alerts", setup_texts)

                # Slightly narrower default horizontal opening width (<= 760px at 100% DPI)
                root.winfo_reqwidth = lambda: 680
                dash._apply_medium_window_geometry()
                geom = root.config.get("geometry", "")
                width_str = geom.split("x")[0]
                self.assertTrue(width_str.isdigit(), f"Unexpected geometry: {geom}")
                self.assertLessEqual(int(width_str), 760)
                self.assertGreaterEqual(int(width_str), 680)

    def test_tools_button_removed_and_single_line_stats_bar(self):
        root = _FakeRoot()
        dash = app.IKAgentDashboard(root)
        time.sleep(0.1)

        # Tools button and legacy panel buttons/methods are completely gone
        for removed in (
            "btn_agent_tools",
            "btn_reliability_panel",
            "btn_metrics_panel",
            "btn_playbook_panel",
            "btn_shadow_panel",
            "open_agent_tools_panel",
            "open_shadow_panel",
            "open_playbook_panel",
            "open_metrics_panel",
        ):
            self.assertFalse(hasattr(dash, removed), f"Removed Tools attribute {removed} should not exist")

        # Merged single-line stats bar holds useful dashboard metrics with no Mode: indicator
        self.assertFalse(hasattr(dash, "metrics_line_var"))
        stats_text = dash.stats_var.get()
        for token in ("Cycles:", "Upgrades:", "Troops:", "Research:", "Farmed:", "Idle:"):
            self.assertIn(token, stats_text)
        self.assertNotIn("Mode:", stats_text)
        self.assertNotIn("Upgrades/d:", stats_text)

        # Refresh button sits in the Live Logs footer matching Clear Logs sizing
        self.assertTrue(hasattr(dash, "btn_refresh_brain"))
        self.assertTrue(hasattr(dash, "btn_clear_logs"))
        self.assertEqual(dash.btn_refresh_brain.cget("pady"), dash.btn_clear_logs.cget("pady"))
        self.assertEqual(dash.btn_refresh_brain.cget("padx"), dash.btn_clear_logs.cget("padx"))
        self.assertEqual(dash.btn_refresh_brain.cget("font"), dash.btn_clear_logs.cget("font"))

    def test_format_stats_line_merged_single_line_metrics(self):
        default_line = app.format_stats_line(app.extract_stats(None))
        self.assertEqual(
            default_line,
            "Cycles: 0 | Upgrades: 0 | Troops: 0 | Research: 0 | Farmed: 0 | Idle: 0%",
        )
        self.assertNotIn("Mode:", default_line)
        self.assertNotIn("Upgrades/d:", default_line)
        self.assertNotIn("\n", default_line)

        filled_line = app.format_stats_line(
            {
                "cycles": 12,
                "upgrades_started": 5,
                "troops_trained": 8,
                "research_started": 3,
                "resources_gathered": 14,
            },
            idle_pct=12.4,
        )
        self.assertEqual(
            filled_line,
            "Cycles: 12 | Upgrades: 5 | Troops: 8 | Research: 3 | Farmed: 14 | Idle: 12%",
        )
        self.assertNotIn("Mode:", filled_line)



class TestNewFeaturesAndTemplates(unittest.TestCase):
    def _runtime_stubs(self):
        return TestPureHelpers()._missing_runtime_module_stubs()

    def test_all_29_cropped_templates_exist_and_are_valid_pngs(self):
        expected = [
            "hall_of_immortals_free_bubble.png",
            "hall_of_immortals_free_btn.png",
            "back_arrow.png",
            "dragon_cave_bubble.png",
            "dragon_upgrade_btn.png",
            "dragon_domesticate_btn.png",
            "alliance_gifts_icon.png",
            "alliance_help.png",
            "missions_icon.png",
            "close_btn.png",
            "close_btn_blue.png",
            "tab_activity_gifts.png",
            "tab_golden_gifts.png",
            "claim_btn.png",
            "free_claim_btn.png",
            "claim_all_btn.png",
            "tab_growth_mission.png",
            "tab_daily_mission.png",
            "tab_alliance_missions.png",
            "alliance_big_chest.png",
            "alliance_chest_green.png",
            "alliance_chest_blue.png",
            "alliance_chest_purple.png",
            "resource_farm.png",
            "resource_logging_camp.png",
            "resource_stone_deposit.png",
            "resource_iron.png",
            "search_ungathered_only.png",
            "world_search_confirm_btn.png",
            "gather_btn.png",
        ]
        tpl_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates")
        for fname in expected:
            fpath = os.path.join(tpl_dir, fname)
            self.assertTrue(os.path.isfile(fpath), f"Missing template: {fname}")
            with open(fpath, "rb") as fh:
                hdr = fh.read(24)
            self.assertEqual(hdr[:8], b"\x89PNG\r\n\x1a\n", f"Invalid PNG header: {fname}")
            w = int.from_bytes(hdr[16:20], "big")
            h = int.from_bytes(hdr[20:24], "big")
            self.assertGreater(w, 10, f"Template too narrow: {fname}")
            self.assertGreater(h, 10, f"Template too short: {fname}")

    def test_anti_occupied_resource_and_pvp_warning_guards(self):
        with mock.patch.dict(sys.modules, self._runtime_stubs()):
            import bot

            # Open Farm node WITH harmless regional buff ("Occupy Hesperus +20K/h")
            open_farm_ocr = [
                ("Farm", "Lv.4 Farm", 960, 360),
                ("Reserves", "Reserves", 880, 440),
                ("200000", "200,000", 1040, 440),
                ("Speed Up resource gathering", "Speed Up resource gathering", 960, 520),
                ("Occupy Hesperus", "Occupy Hesperus +20K/h", 960, 560),
                ("Gather", "Gather", 960, 720),
            ]
            occupied, reason = bot.is_resource_node_occupied(open_farm_ocr)
            self.assertFalse(occupied, f"Open tile falsely blocked: {reason}")

            # Player-occupied tiles must ALWAYS be rejected
            for label, ocr in [
                ("empty", []),
                ("attack_btn", [("Farm", "Farm", 960, 360), ("Attack", "Attack", 900, 720), ("Gather", "Gather", 1020, 720)]),
                ("scout_btn", [("Iron", "Iron", 960, 360), ("Scout", "Scout", 900, 720), ("Gather", "Gather", 1020, 720)]),
                ("occupied_by", [("Occupied by LordX", "Occupied by LordX", 960, 480), ("Gather", "Gather", 960, 720)]),
                ("peace_shield", [("Break your Peace Shield", "Break your Peace Shield", 960, 500), ("Gather", "Gather", 960, 720)]),
                ("no_gather", [("Logging Camp", "Logging Camp", 960, 360), ("Troops Inside", "Troops Inside", 960, 500)]),
            ]:
                is_occ, _ = bot.is_resource_node_occupied(ocr)
                self.assertTrue(is_occ, f"Expected occupied=True for case {label}")

            # Post-Gather PvP / already-occupied warning dialog
            self.assertTrue(
                bot.is_pvp_or_occupied_warning(
                    [("Warning", "This tile is already occupied by another Lord.", 960, 500), ("Cancel", "Cancel", 800, 680)]
                )
            )
            self.assertTrue(
                bot.is_pvp_or_occupied_warning(
                    [("Shield", "Attacking will break your Peace Shield", 960, 500)]
                )
            )
            self.assertFalse(
                bot.is_pvp_or_occupied_warning(
                    [("Deploy Troops", "Deploy Troops", 960, 120), ("March", "March", 1600, 960)]
                )
            )

    def test_daily_resource_rotation_and_ungathered_filter_and_occupied_abort(self):
        with mock.patch.dict(sys.modules, self._runtime_stubs()):
            import bot

            agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
            agent.screen_w = 1920
            agent.screen_h = 1080
            agent._daily_resource_idx = 0

            # Cycles cleanly across all 4 daily resource types
            cycle = [agent.choose_next_daily_resource()["name"] for _ in range(5)]
            self.assertEqual(cycle, ["Farm", "Logging Camp", "Stone Deposit", "Iron", "Farm"])

            # _ensure_ungathered_only_checked taps the circular toggle to the left of the matched label
            taps = []
            agent.tap = lambda x, y: taps.append((x, y))
            agent.find_all_matches = lambda _s, tpl, threshold=0.78: [(600, 820)] if "search_ungathered_only" in tpl else []
            with mock.patch.object(bot.time, "sleep"):
                self.assertTrue(agent._ensure_ungathered_only_checked(None, []))
            self.assertEqual(taps, [(480, 820)])

            # Occupied node aborts before Gather and NEVER taps March
            called_actions = []
            states = iter([
                (None, [("Farm", "Farm", 960, 540)]),
                (None, [("Farm", "Farm", 960, 360), ("Occupied by Rival", "Occupied by Rival", 960, 480), ("Attack", "Attack", 900, 720)]),
            ])
            agent.capture_state = lambda: next(states)
            agent.tap_text_ocr = lambda _ocr, targets, *_a: (called_actions.append(list(targets)) or True)
            agent.find_and_tap = lambda _s, tpl, *_a: (called_actions.append(tpl) or True)
            with mock.patch.object(bot.time, "sleep"):
                self.assertFalse(agent._locate_and_tap_world_target(["Farm"], "Gather"))
            self.assertIn("templates/close_btn.png", called_actions)
            self.assertNotIn(["March", "Deploy", "Send"], called_actions)

            # Post-Gather PvP warning dialog aborts with Cancel and NEVER taps March
            called_pvp = []
            states_pvp = iter([
                (None, [("Iron", "Iron", 960, 540)]),
                (None, [("Iron", "Iron", 960, 360), ("Gather", "Gather", 960, 720)]),
                (None, [("Alert", "This tile is already occupied by another Lord", 960, 500), ("Cancel", "Cancel", 800, 680)]),
            ])
            agent.capture_state = lambda: next(states_pvp)
            agent.tap_text_ocr = lambda _ocr, targets, *_a: (called_pvp.append(list(targets)) or True)
            agent.find_and_tap = lambda _s, tpl, *_a: (called_pvp.append(tpl) or True)
            with mock.patch.object(bot.time, "sleep"):
                self.assertFalse(agent._locate_and_tap_world_target(["Iron"], "Gather"))
            self.assertIn(["Cancel"], called_pvp)
            self.assertNotIn(["March", "Deploy", "Send"], called_pvp)

    def test_free_summon_dragon_upgrade_alliance_gifts_and_missions_chests(self):
        with mock.patch.dict(sys.modules, self._runtime_stubs()):
            import bot

            agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
            agent.screen_w = 1920
            agent.screen_h = 1080

            with mock.patch.object(bot.time, "sleep"):
                # 1. Free Summon: claims 1 free attempt, stops when only paid/timer buttons remain
                taps = []
                exited = []
                summon_screens = iter([
                    (None, [("Free", "Free", 220, 900), ("10", "10", 480, 900)]),
                    (None, [("Skip", "Skip", 1650, 980)]),
                    (None, [("Confirm", "Confirm", 960, 900)]),
                    # Second loop: no Free button, only Next Free Attempt & paid 1 / 9
                    (None, [("Next Free Attempt: 21:04:53", "Next Free Attempt: 21:04:53", 1400, 950), ("1", "1", 1420, 900), ("9", "9", 1680, 900)]),
                    (None, []),  # Exit screen
                ])
                agent.capture_state = lambda: next(summon_screens)
                agent.tap = lambda x, y: taps.append((x, y))
                agent.tap_text_ocr = lambda ocr, targets, *_a: any(
                    t.lower() in (n or "").lower() for n, _, _, _ in ocr for t in targets
                )

                def _fake_find_tap_summon(_s, tpl, *_a):
                    if tpl == "templates/hall_of_immortals_free_bubble.png":
                        return True
                    if tpl == "templates/back_arrow.png":
                        exited.append(tpl)
                        return True
                    return False

                agent.find_and_tap = _fake_find_tap_summon
                self.assertEqual(agent.claim_free_summon(None, []), 1)
                self.assertIn((220, 900), taps)
                self.assertNotIn((1420, 900), taps)
                self.assertEqual(exited, ["templates/back_arrow.png"])

                # 2. Dragon Upgrade: upgrades once, stops cleanly on Insufficient popup
                dragon_screens = iter([
                    (None, [("Upgrade", "Upgrade", 1740, 1000)]),
                    (None, [("Insufficient Gold", "Insufficient Gold", 960, 500)]),
                    (None, []),  # Exit screen
                ])
                dragon_taps = []
                agent.capture_state = lambda: next(dragon_screens)
                agent.find_and_tap = lambda _s, tpl, *_a: (dragon_taps.append(tpl) or tpl in (
                    "templates/dragon_cave_bubble.png",
                    "templates/dragon_upgrade_btn.png",
                    "templates/close_btn.png",
                    "templates/back_arrow.png",
                ))
                self.assertEqual(agent.check_dragon_upgrade(None, []), 1)
                self.assertIn("templates/close_btn.png", dragon_taps)
                self.assertIn("templates/back_arrow.png", dragon_taps)

                # 3. Alliance Gifts: Activity (Claim All) + Golden (1 Claim row)
                gift_seq = [
                    "templates/alliance_gifts_icon.png",
                    "templates/tab_activity_gifts.png",
                    "templates/claim_all_btn.png",
                    "templates/tab_golden_gifts.png",
                    "templates/claim_btn.png",
                    "templates/close_btn.png",
                ]
                seen_gifts = []
                agent.capture_state = lambda: (None, [])
                agent.tap_text_ocr = lambda *_a, **_kw: False

                def _fake_find_tap_gifts(_s, tpl, *_a):
                    if gift_seq and gift_seq[0] == tpl:
                        seen_gifts.append(gift_seq.pop(0))
                        return True
                    return False

                agent.find_and_tap = _fake_find_tap_gifts
                self.assertEqual(agent.claim_alliance_gifts(None, []), 2)
                self.assertEqual(len(gift_seq), 0)

                # 4. Missions & Chests: Growth Claim All + Daily Claim All + Alliance Big & Green Chests
                mission_hits = {
                    "templates/missions_icon.png": 1,
                    "templates/tab_growth_mission.png": 1,
                    "templates/tab_daily_mission.png": 1,
                    "templates/claim_all_btn.png": 2,
                    "templates/tab_alliance_missions.png": 1,
                    "templates/back_arrow.png": 1,
                }
                agent.capture_state = lambda: (None, [])
                agent.tap_text_ocr = lambda *_a, **_kw: False

                def _fake_find_tap_missions(_s, tpl, *_a):
                    if mission_hits.get(tpl, 0) > 0:
                        mission_hits[tpl] -= 1
                        return True
                    return False

                agent.find_and_tap = _fake_find_tap_missions
                agent.find_all_matches = lambda _s, tpl, threshold=0.80: (
                    [(420, 480)] if tpl in ("templates/alliance_big_chest.png", "templates/alliance_chest_green.png") else []
                )
                self.assertEqual(agent.claim_missions_and_chests(None, []), 4)

    def test_all_11_research_and_gather_templates_valid_and_within_1080p(self):
        expected = [
            "academy_research_bubble.png",
            "research_menu.png",
            "research_banner_production.png",
            "research_banner_troops.png",
            "research_tab_production.png",
            "research_tab_troops.png",
            "research_tab_troops_active.png",
            "research_open_arrow.png",
            "research_help_bubble.png",
            "research_btn_label.png",
            "gather_confirm_btn.png",
            "gather_refill_btn.png",
        ]
        tpl_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates")
        for fname in expected:
            fpath = os.path.join(tpl_dir, fname)
            self.assertTrue(os.path.isfile(fpath), f"Missing template: {fname}")
            with open(fpath, "rb") as fh:
                hdr = fh.read(24)
            self.assertEqual(hdr[:8], b"\x89PNG\r\n\x1a\n", f"Invalid PNG header: {fname}")
            w = int.from_bytes(hdr[16:20], "big")
            h = int.from_bytes(hdr[20:24], "big")
            self.assertGreater(w, 10, f"Template too narrow: {fname}")
            self.assertGreater(h, 10, f"Template too short: {fname}")
            self.assertLess(w, 1920, f"Template wider than 1080p screen: {fname} ({w}x{h})")
            self.assertLess(h, 1080, f"Template taller than 1080p screen: {fname} ({w}x{h})")

    def test_research_open_vs_grey_locked_detection_and_priority_ordering(self):
        with mock.patch.dict(sys.modules, self._runtime_stubs()):
            import bot

            # Build synthetic 400x225 BGR frame with 1 colorful open icon and 1 greyscale locked icon
            w, h = 400, 225
            bg = (50, 52, 56)
            grey_icon = (128, 128, 128)
            green_open_icon = (60, 210, 80)  # High chroma (green)
            frame = [[bg for _ in range(w)] for _ in range(h)]

            def paint(x1, y1, x2, y2, color):
                for yy in range(max(0, y1), min(h, y2)):
                    for xx in range(max(0, x1), min(w, x2)):
                        frame[yy][xx] = color

            # Open colorful box around cx=150, cy=100 (icon at x=105..145)
            paint(105, 85, 145, 115, green_open_icon)
            # Grey locked box around cx=300, cy=100 (icon at x=255..295)
            paint(255, 85, 295, 115, grey_icon)

            self.assertFalse(bot.is_research_node_grey_locked(frame, 150, 100, w, h))
            self.assertTrue(bot.is_research_node_grey_locked(frame, 300, 100, w, h))

            # Production tree: brand-new open box (Easy Quarrying 0/10) must rank first; 10/10 maxed & active timer excluded
            prod_ocr = [
                ("Speedy Construction", "Speedy Construction", 320, 500),
                ("4/10", "4/10", 300, 540),
                ("Bumper Harvest", "Bumper Harvest", 1120, 120),
                ("10/10", "10/10", 1100, 160),  # Maxed -> must skip!
                ("Easy Quarrying", "Easy Quarrying", 1120, 560),
                ("0/10", "0/10", 1100, 600),  # Brand-new open box -> must rank #1!
                ("Farm Extension", "Farm Extension", 1620, 120),
                ("1/10", "1/10", 1600, 160),
                ("04:08:18", "04:08:18", 1620, 210),  # Actively researching -> must skip!
            ]
            cands = bot.select_open_research_candidates(prod_ocr, arrow_points=[(1040, 560), (240, 500)])
            names = [c["name"] for c in cands]
            self.assertEqual(names[0], "Easy Quarrying")
            self.assertNotIn("Bumper Harvest", names)
            self.assertNotIn("Farm Extension", names)

            # Troops tree: 4 grey locked boxes have no x/10 & no arrow -> ONLY open prerequisite Superhuman Speed chosen!
            troops_ocr = [
                ("Superhuman Speed", "Superhuman Speed", 340, 520),
                ("1/10", "1/10", 320, 565),
                ("Split the Earth", "Split the Earth", 1150, 160),
                ("Forest of Blades", "Forest of Blades", 1150, 400),
                ("Strength of a Thousand", "Strength of a Thousand", 1150, 640),
                ("Arrow Storm", "Arrow Storm", 1150, 880),
            ]
            troop_cands = bot.select_open_research_candidates(troops_ocr, arrow_points=[(260, 500)])
            self.assertEqual([c["name"] for c in troop_cands], ["Superhuman Speed"])

            # Research tree timer extractor: reads active tree timer, ignores static modal cost with 'Research' button
            self.assertEqual(bot.extract_research_tree_timer(prod_ocr), 4 * 3600 + 8 * 60 + 18)
            self.assertIsNone(
                bot.extract_research_tree_timer([("Research", "Research", 960, 820), ("02:05:00", "02:05:00", 960, 860)])
            )

    def test_academy_research_scrolls_starts_research_taps_help_and_records_timer(self):
        with mock.patch.dict(sys.modules, self._runtime_stubs()):
            import bot
            import brain_lock

            with tempfile.TemporaryDirectory() as tmpdir:
                tmp_brain = os.path.join(tmpdir, "agent_brain.json")
                tmp_default = os.path.join(tmpdir, "agent_brain.default.json")
                tmp_lock = os.path.join(tmpdir, "agent_brain.json.lock")
                with mock.patch.object(brain_lock, "BRAIN_FILE", tmp_brain), mock.patch.object(
                    brain_lock, "DEFAULT_BRAIN_FILE", tmp_default
                ), mock.patch.object(brain_lock, "LOCK_FILE", tmp_lock), mock.patch.object(bot.time, "sleep"):
                    agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
                    agent.screen_w = 1920
                    agent.screen_h = 1080
                    agent.brain = brain_lock.load_brain()
                    agent._research_cat_idx = 0

                    tapped_pts = []
                    scrolled = []
                    help_tapped = []
                    exited = []
                    agent.tap = lambda x, y: tapped_pts.append((x, y))
                    agent.swipe_research_tree_right = lambda: scrolled.append("right")
                    agent._telemetry_log_action = lambda *_a, **_kw: 1
                    agent._telemetry_log_outcome = lambda *_a, **_kw: None
                    agent.tap_text_ocr = lambda *_a, **_kw: False
                    agent.extract_active_screen_timers = lambda *_a, **_kw: []

                    # Sequence of capture_state screens:
                    # 1. Academy Hall (bookcases)
                    # 2. Academy Hall before entering Production
                    # 3. Tech Tree Page 0 -> only maxed 10/10 box -> forces horizontal scroll!
                    # 4. Tech Tree Page 1 -> newly open Farm Extension 0/10!
                    # 5. Research Detail Modal -> Research button visible!
                    # 6. Post-Research screen -> Research Help handshake bubble visible!
                    # 7. Post-Help screen -> live 04:08:18 timer visible!
                    # 8-9. Exit screens
                    screens = iter([
                        ("hall", [("Production", "Production", 360, 420)]),
                        ("hall", [("Production", "Production", 360, 420)]),
                        ("page0", [("Speedy Construction", "Speedy Construction", 320, 500), ("10/10", "10/10", 300, 540)]),
                        ("page1", [("Farm Extension", "Farm Extension", 920, 320), ("0/10", "0/10", 900, 365)]),
                        ("modal", [("Farm Extension", "Farm Extension", 960, 200), ("Research", "Research", 1200, 820)]),
                        ("after_start", [("Farm Extension", "Farm Extension", 920, 320), ("0/10", "0/10", 900, 365)]),
                        ("after_help", [("Farm Extension", "Farm Extension", 920, 320), ("04:08:18", "04:08:18", 920, 420)]),
                        ("exit1", []),
                        ("exit2", []),
                    ])
                    agent.capture_state = lambda: next(screens, ("done", []))

                    def _fake_find_tap(scr, tpl, *_a, **_kw):
                        if scr == "city" and tpl == "templates/academy_research_bubble.png":
                            return True
                        if scr == "hall" and tpl == "templates/research_banner_production.png":
                            return True
                        if scr == "modal" and tpl == "templates/research_btn_label.png":
                            return True
                        if scr == "after_start" and tpl == "templates/research_help_bubble.png":
                            help_tapped.append(tpl)
                            return True
                        if scr in ("exit1", "exit2") and tpl == "templates/back_arrow.png":
                            exited.append(scr)
                            return True
                        return False

                    def _fake_find_all(scr, tpl, *_a, **_kw):
                        if scr == "page1" and tpl == "templates/research_open_arrow.png":
                            return [(840, 320)]
                        if scr == "modal" and tpl == "templates/research_btn_label.png":
                            return [(1200, 820)]
                        return []

                    agent.find_and_tap = _fake_find_tap
                    agent.find_all_matches = _fake_find_all

                    live_sec = agent.check_academy_research("city")
                    self.assertEqual(scrolled, ["right"])
                    self.assertEqual(help_tapped, ["templates/research_help_bubble.png"])
                    self.assertEqual(live_sec, 4 * 3600 + 8 * 60 + 18)
                    self.assertEqual(len(exited), 2)
                    self.assertEqual(agent.brain["stats"]["research_started"], 1)
                    self.assertIn("Academy Research", agent.brain["active_timers"])

    def test_gather_resources_confirm_button_template(self):
        with mock.patch.dict(sys.modules, self._runtime_stubs()):
            import bot

            agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
            agent.screen_w = 1920
            agent.screen_h = 1080
            confirmed = []
            states = iter([
                ("map", [("Farm", "Farm", 960, 540)]),
                ("node", [("Farm", "Farm", 960, 360), ("Gather", "Gather", 960, 720)]),
                ("deploy", [("Gather Resources", "Gather Resources", 960, 120), ("Refill", "Refill", 640, 625), ("Gather", "Gather", 920, 625)]),
            ])
            agent.capture_state = lambda: next(states)
            agent.tap_text_ocr = lambda _ocr, targets, *_a: True
            agent.find_and_tap = lambda scr, tpl, *_a, **_kw: (
                (confirmed.append(tpl) or True)
                if (scr == "node" and tpl == "templates/gather_btn.png")
                or (scr == "deploy" and tpl == "templates/gather_confirm_btn.png")
                else False
            )
            with mock.patch.object(bot.time, "sleep"):
                self.assertTrue(agent._locate_and_tap_world_target(["Farm"], "Gather"))
            self.assertIn("templates/gather_confirm_btn.png", confirmed)


class TestDailyLogsDiaryAndArchiving(unittest.TestCase):
    def test_daily_debug_handler_creates_per_day_files_and_rolls_over_at_midnight(self):
        import datetime
        import logging
        from pathlib import Path
        import data_store

        with tempfile.TemporaryDirectory() as tmpdir:
            legacy = Path(tmpdir) / "ik_agent.log"
            legacy.write_text("legacy line untouched\n", encoding="utf-8")

            clock = {"now": datetime.datetime(2026, 4, 10, 23, 59, 50)}
            rollovers: list[tuple[str, str]] = []
            handler = data_store.DailyDebugFileHandler(
                data_dir=tmpdir,
                now_fn=lambda: clock["now"],
                on_rollover=lambda prev_d, new_d: rollovers.append((prev_d, new_d)),
            )
            handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
            test_logger = logging.getLogger("TestDailyRolloverLogger")
            test_logger.setLevel(logging.INFO)
            test_logger.propagate = False
            test_logger.handlers.clear()
            test_logger.addHandler(handler)

            try:
                test_logger.info("Before midnight message")
                clock["now"] = datetime.datetime(2026, 4, 11, 0, 0, 5)
                test_logger.info("After midnight message")
            finally:
                test_logger.removeHandler(handler)
                handler.close()

            day1 = Path(tmpdir) / "logs" / "debug-2026-04-10.log"
            day2 = Path(tmpdir) / "logs" / "debug-2026-04-11.log"
            self.assertTrue(day1.is_file())
            self.assertTrue(day2.is_file())
            self.assertIn("[INFO] Before midnight message", day1.read_text(encoding="utf-8"))
            self.assertIn("[INFO] After midnight message", day2.read_text(encoding="utf-8"))
            self.assertEqual(rollovers, [("2026-04-10", "2026-04-11")])
            self.assertEqual(legacy.read_text(encoding="utf-8"), "legacy line untouched\n")

    def test_app_log_viewer_reads_new_debug_file_across_midnight_rollover(self):
        import collections
        import datetime

        with tempfile.TemporaryDirectory() as tmpdir:
            logs_dir = os.path.join(tmpdir, "logs")
            os.makedirs(logs_dir, exist_ok=True)
            day1_path = os.path.join(logs_dir, "debug-2026-04-10.log")
            day2_path = os.path.join(logs_dir, "debug-2026-04-11.log")
            with open(day1_path, "w", encoding="utf-8") as fh:
                fh.write("2026-04-10 23:59:00 [INFO] Day 1 first line\n")

            clock = {"now": datetime.datetime(2026, 4, 10, 23, 59, 30)}
            dash = app.IKAgentDashboard.__new__(app.IKAgentDashboard)
            dash._closing = False
            dash._poll_tick = 0
            dash._env_ready = False
            dash.bot_proc = None
            dash.teach_proc = None
            dash._log_data_dir = tmpdir
            dash._now_fn = lambda: clock["now"]
            dash._current_debug_log_path = dash._resolve_debug_log_path()
            dash.log_pos = 0
            dash.teach_log_pos = 0
            dash._log_buffers = {
                "all": collections.deque(maxlen=200),
                "bot": collections.deque(maxlen=200),
                "learner": collections.deque(maxlen=200),
            }
            seen: list[tuple[str, str]] = []
            dash.append_log = lambda text, source="bot": seen.append((source, text))
            dash._has_active_cooldowns = lambda: False
            dash._safe_after = lambda *_a, **_kw: None

            with mock.patch.object(app, "TEACH_LOG", os.path.join(tmpdir, "teach_agent.log")):
                dash._poll_status_and_logs()
                self.assertEqual(len(seen), 1)
                self.assertIn("Day 1 first line", seen[0][1])

                # Write one trailing line right before midnight AND roll clock to Day 2
                with open(day1_path, "a", encoding="utf-8") as fh:
                    fh.write("2026-04-10 23:59:59 [INFO] Day 1 final line\n")
                with open(day2_path, "w", encoding="utf-8") as fh:
                    fh.write("2026-04-11 00:00:02 [INFO] Day 2 first line\n")

                clock["now"] = datetime.datetime(2026, 4, 11, 0, 0, 5)
                dash._poll_status_and_logs()

            combined = "\n".join(msg for _, msg in seen)
            self.assertIn("Day 1 first line", combined)
            self.assertIn("Day 1 final line", combined)
            self.assertIn("Day 2 first line", combined)
            self.assertEqual(dash._current_debug_log_path, day2_path)

    def test_diary_writes_plain_english_scrubs_secrets_and_never_raises(self):
        import datetime
        from pathlib import Path
        import data_store

        with tempfile.TemporaryDirectory() as tmpdir:
            ts = datetime.datetime(2026, 4, 12, 21, 26, 15)
            ok = data_store.diary("Upgrade started: Castle (verified)", now=ts, data_dir=tmpdir)
            self.assertTrue(ok)
            ok2 = data_store.diary(
                "Webhook https://discord.com/api/webhooks/123/secret_abc token=ghp_1234567890abcdef password=mysecret\nnext",
                now=ts,
                data_dir=tmpdir,
            )
            self.assertTrue(ok2)

            diary_path = Path(tmpdir) / "logs" / "2026-04-12.log"
            self.assertTrue(diary_path.is_file())
            lines = diary_path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(lines[0], "21:26 Upgrade started: Castle (verified)")
            self.assertNotIn("secret_abc", lines[1])
            self.assertNotIn("ghp_1234567890abcdef", lines[1])
            self.assertNotIn("mysecret", lines[1])
            self.assertIn("[REDACTED", lines[1])

            # Must NEVER raise even when filesystem write fails
            with mock.patch("builtins.open", side_effect=OSError("disk full")):
                res = data_store.diary("Should not raise", now=ts, data_dir=tmpdir)
                self.assertFalse(res)

    def test_diary_summary_generation_includes_stats_metrics_and_learned_today(self):
        import datetime
        from pathlib import Path
        import data_store

        with tempfile.TemporaryDirectory() as tmpdir:
            ts_today = datetime.datetime(2026, 4, 12, 14, 0, 0).timestamp()
            ts_yesterday = datetime.datetime(2026, 4, 11, 14, 0, 0).timestamp()
            fake_brain = {
                "stats": {
                    "upgrades_started": 5,
                    "troops_trained": 3,
                    "research_started": 2,
                    "healing_cycles": 4,
                    "resources_farmed": 7,
                    "gnomes_hunted": 6,
                },
                "learned_events": [
                    {"name": "Tower of Knowledge", "kind": "building", "note": "manual tap", "ts": ts_today},
                    {"name": "Old Building", "kind": "building", "note": "yesterday", "ts": ts_yesterday},
                ],
            }
            fake_metrics = {
                "days": [
                    {
                        "date": "2026-04-12",
                        "builder_idle_pct": 12.5,
                        "blocked_rate": 8.0,
                        "recoveries_per_day": 2,
                    }
                ]
            }
            ok = data_store.append_diary_summary(
                date_str="2026-04-12",
                reason="Bot stopped",
                brain=fake_brain,
                daily_metrics=fake_metrics,
                data_dir=tmpdir,
            )
            self.assertTrue(ok)
            diary_path = Path(tmpdir) / "logs" / "2026-04-12.log"
            content = diary_path.read_text(encoding="utf-8")
            self.assertIn("Daily Summary (2026-04-12 | Bot stopped)", content)
            self.assertIn("Upgrades: 5 | Troops: 3 | Research: 2 | Heals: 4 | Gathers: 7 | Gnome hunts: 6", content)
            self.assertIn("Idle builder: 12.5% | Blocked: 8.0% | Recoveries: 2", content)
            self.assertIn("Learned today: Tower of Knowledge", content)
            self.assertNotIn("Old Building", content)

    def test_archive_old_days_verifies_zips_and_protects_today_and_last_7_days(self):
        import datetime
        from pathlib import Path
        import zipfile
        import data_store

        with tempfile.TemporaryDirectory() as tmpdir:
            ref_today = datetime.date(2026, 4, 15)
            logs_dir = Path(tmpdir) / "logs"
            photos_dir = Path(tmpdir) / "photos"
            logs_dir.mkdir(parents=True, exist_ok=True)
            photos_dir.mkdir(parents=True, exist_ok=True)

            # Legacy unrelated file must never be touched
            legacy = Path(tmpdir) / "ik_agent.log"
            legacy.write_text("legacy", encoding="utf-8")

            # Create files for age 0..7 (MUST remain untouched) + age 8 and 10 (MUST be archived)
            for age in (0, 1, 6, 7, 8, 10):
                d_str = (ref_today - datetime.timedelta(days=age)).isoformat()
                diary_p = logs_dir / f"{d_str}.log"
                debug_p = logs_dir / f"debug-{d_str}.log"
                day_photo_dir = photos_dir / d_str
                day_photo_dir.mkdir(parents=True, exist_ok=True)
                photo_p = day_photo_dir / "10-00-00_unknown-screen.jpg"
                diary_p.write_text(f"diary {d_str}\n", encoding="utf-8")
                debug_p.write_text(f"debug {d_str}\n", encoding="utf-8")
                photo_p.write_bytes(b"\xff\xd8\xff\xd9" + d_str.encode("ascii"))

                # Set artificially ancient mtime (30 days old) on age=7 files to prove mtime is ignored!
                if age == 7:
                    old_epoch = time.time() - 30 * 86400
                    os.utime(diary_p, (old_epoch, old_epoch))
                    os.utime(debug_p, (old_epoch, old_epoch))
                    os.utime(photo_p, (old_epoch, old_epoch))

            res = data_store.archive_old_days(days_old=7, data_dir=tmpdir, today=ref_today)
            archived_dates = [item["date"] for item in res["archived"]]
            self.assertEqual(archived_dates, ["2026-04-05", "2026-04-07"])
            self.assertEqual(res["failed"], [])

            # Today and last 7 days (age 0, 1, 6, 7) MUST be untouched
            for age in (0, 1, 6, 7):
                d_str = (ref_today - datetime.timedelta(days=age)).isoformat()
                self.assertTrue((logs_dir / f"{d_str}.log").is_file())
                self.assertTrue((logs_dir / f"debug-{d_str}.log").is_file())
                self.assertTrue((photos_dir / d_str / "10-00-00_unknown-screen.jpg").is_file())
                self.assertFalse((Path(tmpdir) / "archive" / f"{d_str}.zip").exists())

            # Archived days (age 8 and 10) MUST have verified zips and removed originals
            for d_str in ("2026-04-05", "2026-04-07"):
                zpath = Path(tmpdir) / "archive" / f"{d_str}.zip"
                self.assertTrue(zpath.is_file())
                with zipfile.ZipFile(zpath, "r") as zf:
                    self.assertIsNone(zf.testzip())
                    self.assertEqual(
                        sorted(zf.namelist()),
                        sorted([
                            f"logs/{d_str}.log",
                            f"logs/debug-{d_str}.log",
                            f"photos/{d_str}/10-00-00_unknown-screen.jpg",
                        ]),
                    )
                self.assertFalse((logs_dir / f"{d_str}.log").exists())
                self.assertFalse((logs_dir / f"debug-{d_str}.log").exists())
                self.assertFalse((photos_dir / d_str).exists())

            self.assertTrue(legacy.is_file())

    def test_archive_old_days_failure_leaves_originals_intact_and_cleans_partial(self):
        import datetime
        from pathlib import Path
        import zipfile
        import data_store

        with tempfile.TemporaryDirectory() as tmpdir:
            ref_today = datetime.date(2026, 4, 15)
            d_str = "2026-04-01"
            logs_dir = Path(tmpdir) / "logs"
            photos_dir = Path(tmpdir) / "photos" / d_str
            logs_dir.mkdir(parents=True, exist_ok=True)
            photos_dir.mkdir(parents=True, exist_ok=True)
            diary_p = logs_dir / f"{d_str}.log"
            photo_p = photos_dir / "09-00-00_new-screen.jpg"
            diary_p.write_text("keep me safe\n", encoding="utf-8")
            photo_p.write_bytes(b"\xff\xd8\xff\xd9")

            with mock.patch.object(zipfile.ZipFile, "testzip", return_value="logs/2026-04-01.log"):
                res = data_store.archive_old_days(days_old=7, data_dir=tmpdir, today=ref_today)

            self.assertEqual(res["archived"], [])
            self.assertEqual(len(res["failed"]), 1)
            self.assertTrue(diary_p.is_file())
            self.assertTrue(photo_p.is_file())
            arch_dir = Path(tmpdir) / "archive"
            self.assertEqual(list(arch_dir.iterdir()), [])

    def test_archive_old_days_never_overwrites_existing_zip(self):
        import datetime
        from pathlib import Path
        import data_store

        with tempfile.TemporaryDirectory() as tmpdir:
            ref_today = datetime.date(2026, 4, 15)
            d_str = "2026-04-01"
            logs_dir = Path(tmpdir) / "logs"
            arch_dir = Path(tmpdir) / "archive"
            logs_dir.mkdir(parents=True, exist_ok=True)
            arch_dir.mkdir(parents=True, exist_ok=True)

            existing_zip = arch_dir / f"{d_str}.zip"
            existing_zip.write_bytes(b"EXISTING_ARCHIVE_SENTINEL")

            (logs_dir / f"{d_str}.log").write_text("second batch\n", encoding="utf-8")
            res1 = data_store.archive_old_days(days_old=7, data_dir=tmpdir, today=ref_today)
            self.assertEqual(len(res1["archived"]), 1)
            self.assertEqual(res1["archived"][0]["zip_path"], str(arch_dir / f"{d_str}-2.zip"))
            self.assertEqual(existing_zip.read_bytes(), b"EXISTING_ARCHIVE_SENTINEL")

            (logs_dir / f"{d_str}.log").write_text("third batch\n", encoding="utf-8")
            res2 = data_store.archive_old_days(days_old=7, data_dir=tmpdir, today=ref_today)
            self.assertEqual(len(res2["archived"]), 1)
            self.assertEqual(res2["archived"][0]["zip_path"], str(arch_dir / f"{d_str}-3.zip"))
            self.assertEqual(existing_zip.read_bytes(), b"EXISTING_ARCHIVE_SENTINEL")


class TestLearnerAccuracyPatternsAndMutualExclusion(unittest.TestCase):
    @staticmethod
    def _runtime_stubs():
        import types

        stubs: dict[str, Any] = {}
        for mod_name in ("psutil", "cv2", "numpy", "ppadb", "ppadb.client", "rapidocr_onnxruntime"):
            if mod_name not in sys.modules:
                stubs[mod_name] = types.SimpleNamespace()
        if "psutil" in stubs:
            stubs["psutil"].pid_exists = lambda _pid: False
        if "cv2" in stubs:
            stubs["cv2"].IMREAD_COLOR = 1
            stubs["cv2"].imdecode = lambda arr, _flag: arr
        if "numpy" in stubs:
            stubs["numpy"].uint8 = int
            stubs["numpy"].ndarray = object
            stubs["numpy"].frombuffer = lambda raw, _dt: raw
        if "ppadb.client" in stubs:
            stubs["ppadb.client"].Client = object
        if "rapidocr_onnxruntime" in stubs:
            stubs["rapidocr_onnxruntime"].RapidOCR = object
        return stubs

    def test_pre_tap_frame_buffer_chooses_newest_before_tap_and_falls_back_when_none(self):
        with mock.patch.dict(sys.modules, self._runtime_stubs()):
            import teach_agent as ta

            buf = ta.PreTapFrameBuffer(maxlen=4, interval_sec=0.7)
            buf.push_frame("frame_100_0", timestamp=100.0)
            buf.push_frame("frame_100_7", timestamp=100.7)
            buf.push_frame("frame_101_4", timestamp=101.4)
            buf.push_frame("frame_102_1", timestamp=102.1)
            self.assertEqual(len(buf), 4)

            # Tap at 101.5 -> must pick 101.4 (newest strictly before tap), NOT 102.1
            self.assertEqual(buf.get_frame_before(101.5), "frame_101_4")
            # Tap at 100.0 -> no frame strictly before 100.0 -> None
            self.assertIsNone(buf.get_frame_before(100.0))

            # Pushing a 5th frame evicts the oldest (maxlen=4)
            buf.push_frame("frame_102_8", timestamp=102.8)
            self.assertEqual(len(buf), 4)
            self.assertIsNone(buf.get_frame_before(100.5))
            self.assertEqual(buf.get_frame_before(103.0), "frame_102_8")

            # Verify _select_screen_for_tap uses buffered frame without calling device.screencap()
            screencap_calls = []

            class _FakeDev:
                def shell(self, _cmd):
                    return "mCurrentFocus=com.gtarcade.ioe.global"

                def screencap(self):
                    screencap_calls.append("live")
                    return b"live_frame_bytes"

            dev = _FakeDev()
            picked = ta._select_screen_for_tap(dev, tap_ts=101.5, frame_buffer=buf)
            self.assertEqual(picked, "frame_101_4")
            self.assertEqual(screencap_calls, [])

            # Fallback when no earlier frame exists -> calls device.screencap()
            picked_fb = ta._select_screen_for_tap(dev, tap_ts=99.0, frame_buffer=buf)
            self.assertEqual(picked_fb, b"live_frame_bytes")
            self.assertEqual(screencap_calls, ["live"])

            # Non-overlapping capture guard: if _capture_lock is already held, capture_once returns False immediately
            self.assertTrue(buf._capture_lock.acquire(blocking=False))
            try:
                self.assertFalse(buf.capture_once(dev))
            finally:
                buf._capture_lock.release()

    def test_touch_stream_parser_tap_vs_swipe_long_press_and_syn_report_fallback(self):
        with mock.patch.dict(sys.modules, self._runtime_stubs()):
            import teach_agent as ta

            # 1920x1080 with max_x=1920, max_y=1080 for direct hex pixel coordinates
            # 3% of 1920 = 57.6 px
            parser = ta.TouchStreamParser(width=1920, height=1080, max_x=1920, max_y=1080)

            # 1. Real tap (< 0.35s and < 57.6px) with both ABS_MT_TRACKING_ID and BTN_TOUCH -> emitted ONCE
            self.assertIsNone(parser.feed_line("EV_ABS ABS_MT_TRACKING_ID 00000001", timestamp=10.00))
            self.assertIsNone(parser.feed_line("EV_KEY BTN_TOUCH DOWN", timestamp=10.00))
            self.assertIsNone(parser.feed_line(f"EV_ABS ABS_MT_POSITION_X {900:08x}", timestamp=10.01))
            self.assertIsNone(parser.feed_line(f"EV_ABS ABS_MT_POSITION_Y {500:08x}", timestamp=10.01))
            self.assertIsNone(parser.feed_line(f"EV_ABS ABS_MT_POSITION_X {908:08x}", timestamp=10.05))
            evt = parser.feed_line("EV_ABS ABS_MT_TRACKING_ID ffffffff", timestamp=10.12)
            self.assertEqual(evt, (908, 500, 10.00))
            # Trailing BTN_TOUCH UP must NOT double-fire
            self.assertIsNone(parser.feed_line("EV_KEY BTN_TOUCH UP", timestamp=10.12))

            # 2. Swipe (200px >= 57.6px in 0.15s) -> ignored
            self.assertIsNone(parser.feed_line("EV_KEY BTN_TOUCH DOWN", timestamp=20.00))
            self.assertIsNone(parser.feed_line(f"EV_ABS ABS_MT_POSITION_X {400:08x}", timestamp=20.01))
            self.assertIsNone(parser.feed_line(f"EV_ABS ABS_MT_POSITION_Y {500:08x}", timestamp=20.01))
            self.assertIsNone(parser.feed_line(f"EV_ABS ABS_MT_POSITION_X {600:08x}", timestamp=20.08))
            self.assertIsNone(parser.feed_line("EV_KEY BTN_TOUCH UP", timestamp=20.15))

            # 3. Long press (0.50s >= 0.35s, 0px move) -> ignored
            self.assertIsNone(parser.feed_line("EV_KEY BTN_TOUCH DOWN", timestamp=30.00))
            self.assertIsNone(parser.feed_line(f"EV_ABS ABS_MT_POSITION_X {500:08x}", timestamp=30.01))
            self.assertIsNone(parser.feed_line(f"EV_ABS ABS_MT_POSITION_Y {500:08x}", timestamp=30.01))
            self.assertIsNone(parser.feed_line("EV_KEY BTN_TOUCH UP", timestamp=30.50))

            # 4. Fallback SYN_REPORT mode when NO tracking events are ever seen
            fb_parser = ta.TouchStreamParser(width=1920, height=1080, max_x=1920, max_y=1080)
            self.assertIsNone(fb_parser.feed_line(f"EV_ABS ABS_MT_POSITION_X {700:08x}", timestamp=50.0))
            self.assertIsNone(fb_parser.feed_line(f"EV_ABS ABS_MT_POSITION_Y {400:08x}", timestamp=50.0))
            self.assertEqual(fb_parser.feed_line("EV_SYN SYN_REPORT 00000000", timestamp=50.0), (700, 400, 50.0))
            # Throttled within 1.5s
            fb_parser.feed_line(f"EV_ABS ABS_MT_POSITION_X {710:08x}", timestamp=50.5)
            fb_parser.feed_line(f"EV_ABS ABS_MT_POSITION_Y {410:08x}", timestamp=50.5)
            self.assertIsNone(fb_parser.feed_line("EV_SYN SYN_REPORT 00000000", timestamp=50.5))

    def test_analyze_human_tap_equals_classify_human_tap_action_for_upgrade_task_and_nomatch(self):
        with mock.patch.dict(sys.modules, self._runtime_stubs()):
            import brain_lock
            import teach_agent as ta

            def _box(cx, cy):
                return [[cx - 20, cy - 10], [cx + 20, cy - 10], [cx + 20, cy + 10], [cx - 20, cy + 10]]

            cases = [
                # (label, ocr_items, px, py, expected_4tuple)
                (
                    "whitelisted_upgrade",
                    [("Castle Lv.12", 280, 400), ("Upgrade", 1500, 400)],
                    1500,
                    400,
                    ("upgrade:Castle", "Castle", "builders", True),
                ),
                (
                    "extra_building_upgrade",
                    [("Gate Wall", 260, 420), ("Upgrade", 1500, 420)],
                    1500,
                    420,
                    ("upgrade:Gate Wall", "Gate Wall", "builders", False),
                ),
                (
                    "task_tap",
                    [("Train", 900, 520)],
                    905,
                    522,
                    ("train", "Train Troops", "troops", True),
                ),
                (
                    "no_match",
                    [("Random Unrelated Label", 300, 200)],
                    900,
                    520,
                    None,
                ),
            ]

            with tempfile.TemporaryDirectory() as tmpdir:
                tmp_brain = os.path.join(tmpdir, "agent_brain.json")
                tmp_default = os.path.join(tmpdir, "agent_brain.default.json")
                tmp_lock = os.path.join(tmpdir, "agent_brain.json.lock")
                db_path = os.path.join(tmpdir, "game_state.db")

                with mock.patch.object(brain_lock, "BRAIN_FILE", tmp_brain), mock.patch.object(
                    brain_lock, "DEFAULT_BRAIN_FILE", tmp_default
                ), mock.patch.object(brain_lock, "LOCK_FILE", tmp_lock), mock.patch.object(
                    ta, "capture_learned_knowledge_async"
                ), mock.patch.object(ta, "_emit_diary_or_log"):
                    for name, items, px, py, expected in cases:
                        direct = ta.classify_human_tap_action(
                            items, px, py, 1920, 1080, include_whitelist_flag=True
                        )
                        self.assertEqual(direct, expected, f"classify mismatch for {name}")
                        fake_ocr_result = [(_box(cx, cy), txt, 0.99) for txt, cx, cy in items]
                        with mock.patch.object(ta, "_get_ocr", return_value=lambda _scr: (fake_ocr_result, None)):
                            analyzed = ta.analyze_human_tap(
                                None,
                                px,
                                py,
                                1920,
                                1080,
                                pre_tap_frame="synthetic_frame",
                                db_path=db_path,
                            )
                        self.assertEqual(analyzed, direct, f"analyze vs classify mismatch for {name}")

    def test_pattern_tables_announcements_hint_ordering_and_never_deleted(self):
        import datetime
        import sqlite3

        with mock.patch.dict(sys.modules, self._runtime_stubs()):
            import game_state as gs

            with tempfile.TemporaryDirectory() as tmpdir:
                db_path = os.path.join(tmpdir, "game_state.db")
                base_dt = datetime.datetime(2026, 4, 10, 14, 0, 0)
                t0 = base_dt.timestamp()

                # Sequence: Castle -> Barracks 3 times (<10 min apart) -> announces ONCE on 3rd time
                all_announcements: list[str] = []
                for idx in range(4):
                    step_t = t0 + idx * 1000.0  # >10 min between pairs so Barracks -> Castle isn't linked
                    r1 = gs.record_learned_pattern("upgrade:Castle", target="Castle", timestamp=step_t, db_path=db_path)
                    all_announcements.extend(r1["announcements"])
                    r2 = gs.record_learned_pattern(
                        "upgrade:Barracks", target="Barracks", timestamp=step_t + 120.0, db_path=db_path
                    )
                    all_announcements.extend(r2["announcements"])

                # Only ONE announcement for Castle -> Barracks on the same day!
                castle_barracks_msgs = [m for m in all_announcements if "after Castle you usually upgrade Barracks" in m]
                self.assertEqual(len(castle_barracks_msgs), 1)
                self.assertIn("(3 times)", castle_barracks_msgs[0])

                # Add another transition Castle -> Academy (5 times) and Castle -> Wall (2 times)
                t_seq = t0 + 10000.0
                for idx in range(5):
                    st = t_seq + idx * 1000.0
                    gs.record_learned_pattern("upgrade:Castle", target="Castle", timestamp=st, db_path=db_path)
                    gs.record_learned_pattern("upgrade:Academy", target="Academy", timestamp=st + 60.0, db_path=db_path)
                t_seq2 = t_seq + 10000.0
                for idx in range(2):
                    st = t_seq2 + idx * 1000.0
                    gs.record_learned_pattern("upgrade:Castle", target="Castle", timestamp=st, db_path=db_path)
                    gs.record_learned_pattern("upgrade:Wall", target="Wall", timestamp=st + 60.0, db_path=db_path)

                # Popup pattern: pre-tap OCR with Upgrade Condition -> upgrade:Wall
                t_pop = t_seq2 + 5000.0
                pop_res = gs.record_learned_pattern(
                    "upgrade:Wall",
                    target="Wall",
                    ocr_items=[("Upgrade Condition", 960, 260), ("Requires Wall Lv.9", 960, 420)],
                    timestamp=t_pop,
                    db_path=db_path,
                )
                self.assertEqual(pop_res["popup_kind"], "upgrade_condition")
                self.assertEqual(pop_res["popup_count"], 1)

                # Pause >= 30 minutes (1800s) -> increments first_after_pause_count
                t_after_pause = t_pop + 2400.0
                pause_res = gs.record_learned_pattern(
                    "train",
                    target="Train Troops",
                    timestamp=t_after_pause,
                    db_path=db_path,
                )
                self.assertTrue(pause_res["first_after_pause"])
                self.assertEqual(pause_res["first_after_pause_count"], 1)

                # Verify get_pattern_hint ordering (count DESC)
                hints = gs.get_pattern_hint("upgrade:Castle", db_path=db_path)
                self.assertEqual([h["action"] for h in hints], ["upgrade:Academy", "upgrade:Barracks", "upgrade:Wall"])
                self.assertEqual([h["count"] for h in hints], [5, 4, 2])

                # Also record an old human action + shadow comparison (>120 days old) + old bot action
                old_ts = t0 - 130 * 86400.0
                gs.record_human_action_and_compare(
                    "upgrade:Castle", target="Castle", decision_type="builders", timestamp=old_ts, db_path=db_path, sync_brain=False
                )
                gs.log_action("upgrade", target="Farm", timestamp=old_ts, db_path=db_path)

                # Run aggressive pruning -> human actions & ALL pattern rows MUST survive untouched!
                gs.prune_old_rows(retention_days=90, now=t0, db_path=db_path)

                conn = sqlite3.connect(db_path)
                try:
                    human_cnt = conn.execute("SELECT COUNT(*) FROM actions WHERE source = 'human'").fetchone()[0]
                    bot_cnt = conn.execute("SELECT COUNT(*) FROM actions WHERE source = 'bot'").fetchone()[0]
                    seq_cnt = conn.execute("SELECT COUNT(*) FROM patterns_sequence").fetchone()[0]
                    time_cnt = conn.execute("SELECT COUNT(*) FROM patterns_time").fetchone()[0]
                    popup_cnt = conn.execute("SELECT COUNT(*) FROM patterns_popup").fetchone()[0]
                    fav_cnt = conn.execute("SELECT COUNT(*) FROM patterns_favorites").fetchone()[0]
                    train_pause = conn.execute(
                        "SELECT first_after_pause_count FROM patterns_favorites WHERE action = 'train'"
                    ).fetchone()[0]
                finally:
                    conn.close()

                self.assertEqual(human_cnt, 1)
                self.assertEqual(bot_cnt, 0)
                self.assertEqual(seq_cnt, 3)
                self.assertGreaterEqual(time_cnt, 1)
                self.assertEqual(popup_cnt, 1)
                self.assertGreaterEqual(fav_cnt, 5)
                self.assertEqual(train_pause, 1)

    def test_learned_events_overflow_appends_to_learned_history_jsonl(self):
        from pathlib import Path

        with mock.patch.dict(sys.modules, self._runtime_stubs()):
            import brain_lock

            with tempfile.TemporaryDirectory() as tmpdir:
                tmp_brain = os.path.join(tmpdir, "agent_brain.json")
                tmp_default = os.path.join(tmpdir, "agent_brain.default.json")
                tmp_lock = os.path.join(tmpdir, "agent_brain.json.lock")
                hist_path = Path(tmpdir) / "learned_history.jsonl"

                with mock.patch.object(brain_lock, "BRAIN_FILE", tmp_brain), mock.patch.object(
                    brain_lock, "DEFAULT_BRAIN_FILE", tmp_default
                ), mock.patch.object(brain_lock, "LOCK_FILE", tmp_lock):
                    # Append 30 distinct (building, note) events -> 25 kept in brain, 5 overflow to learned_history.jsonl
                    events = [
                        {"name": "Castle", "kind": "building", "note": f"Learned step #{i}", "ts": 1000.0 + i}
                        for i in range(30)
                    ]
                    snap = brain_lock.save_brain(learned_events_append=events)
                    self.assertEqual(len(snap["learned_events"]), brain_lock.MAX_LEARNED_EVENTS)
                    self.assertTrue(hist_path.is_file())
                    lines = hist_path.read_text(encoding="utf-8").splitlines()
                    self.assertEqual(len(lines), 5)
                    parsed = [json.loads(ln) for ln in lines]
                    self.assertEqual([p["note"] for p in parsed], [f"Learned step #{i}" for i in range(5)])

                    # Append 2 more events -> 2 more overflow lines appended (total 7 in append-only file)
                    brain_lock.save_brain(
                        learned_events_append=[
                            {"name": "Wall", "kind": "building", "note": "Overflow extra 1", "ts": 2001.0},
                            {"name": "Wall", "kind": "building", "note": "Overflow extra 2", "ts": 2002.0},
                        ]
                    )
                    lines2 = hist_path.read_text(encoding="utf-8").splitlines()
                    self.assertEqual(len(lines2), 7)

    def test_bot_pattern_tiebreaker_stays_at_or_below_half_and_never_breaks(self):
        with mock.patch.dict(sys.modules, self._runtime_stubs()):
            import bot
            import game_state as gs

            with tempfile.TemporaryDirectory() as tmpdir:
                db_path = os.path.join(tmpdir, "game_state.db")
                # Even with a huge count (500), bonus MUST stay strictly <= 0.5
                with mock.patch.object(
                    bot,
                    "get_pattern_hint",
                    return_value=[
                        {"action": "upgrade:Barracks", "count": 500, "last_seen": 100.0},
                        {"action": "upgrade:Wall", "count": 2, "last_seen": 90.0},
                    ],
                ):
                    b_high = bot.compute_pattern_tiebreaker_bonus("upgrade:Castle", "upgrade:Barracks", db_path=db_path)
                    b_low = bot.compute_pattern_tiebreaker_bonus("upgrade:Castle", "upgrade:Wall", db_path=db_path)
                    b_none = bot.compute_pattern_tiebreaker_bonus("upgrade:Castle", "upgrade:Farm", db_path=db_path)
                    self.assertGreater(b_high, 0.0)
                    self.assertLessEqual(b_high, 0.5)
                    self.assertGreater(b_high, b_low)
                    self.assertLessEqual(b_low, 0.5)
                    self.assertEqual(b_none, 0.0)

                # Exception safety: never breaks bot if DB fails
                with mock.patch.object(bot, "get_pattern_hint", side_effect=RuntimeError("db locked")):
                    self.assertEqual(
                        bot.compute_pattern_tiebreaker_bonus("upgrade:Castle", "upgrade:Barracks", db_path=db_path),
                        0.0,
                    )

                # Real DB tie-break test: breaks tie between equal task scores without overriding >0.5 gap
                t0 = 1_750_000_000.0
                for i in range(4):
                    gs.record_learned_pattern("upgrade:Castle", target="Castle", timestamp=t0 + i * 1000.0, db_path=db_path)
                    gs.record_learned_pattern("research", target="Academy Research", timestamp=t0 + i * 1000.0 + 30.0, db_path=db_path)

                agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
                agent._last_completed_action = "upgrade:Castle"
                agent.brain = {
                    "building_scores": {"Castle": 5.0},
                    "task_scores": {
                        "Alliance Help": 10.0,
                        "Collect Troops": 8.5,
                        "Train Troops": 8.5,
                        "Heal Wounded": 8.5,
                        "Academy Research": 8.5,  # Tied with military at 8.5 -> tie-breaker lifts research above military!
                        "Resource Gathering": 7.0,
                        "Gnome Hunting": 7.0,
                    },
                }
                with mock.patch.object(gs, "DB_FILE", db_path):
                    plan = agent.get_task_execution_plan(rng_value=0.5)
                self.assertLess(plan.index("research"), plan.index("military"))

    def test_bot_and_learner_co_run_and_stop_semantics(self):
        class _FakeProc:
            def __init__(self, tag="proc"):
                self.tag = tag
                self.alive = True
                self.terminated = False

            def poll(self):
                return None if self.alive else 0

            def terminate(self):
                self.terminated = True
                self.alive = False

            def wait(self, timeout=None):
                return 0

            def kill(self):
                self.alive = False

        class _FakeBtn:
            def __init__(self):
                self.text = ""
                self.palette = None

            def configure(self, **kw):
                if "text" in kw:
                    self.text = kw["text"]

            def set_palette(self, *args):
                self.palette = args

        class _FakeVar:
            def __init__(self, val):
                self._v = val

            def get(self):
                return self._v

            def set(self, v):
                self._v = v

        def _sync_thread(target, daemon=True):
            class _T:
                def start(self):
                    target()

            return _T()

        def _make_dash():
            dash = app.IKAgentDashboard.__new__(app.IKAgentDashboard)
            dash._closing = False
            dash._starting_bot = False
            dash._bot_start_gen = 0
            dash._learner_started_by_bot = False
            dash.bot_proc = None
            dash.teach_proc = None
            dash.btn_start_bot = _FakeBtn()
            dash.btn_learner = _FakeBtn()
            dash.adb_port_var = _FakeVar("5555")
            dash.vision_model_var = _FakeVar("moondream")
            dash.debug_mode_var = _FakeVar(False)
            dash._logs = []
            dash.append_log = lambda msg, source="bot": dash._logs.append(msg)
            dash._set_button_enabled = lambda *_a, **_kw: None
            dash._set_badge = lambda *_a, **_kw: None
            dash._apply_adb_feedback = lambda *_a, **_kw: None
            dash._safe_after = lambda _ms, fn: fn()
            dash._record_stop_diary_summary = lambda _lbl: None
            return dash

        # Case 1: Start Bot automatically starts Learner; Stop Bot stops BOTH
        dash1 = _make_dash()
        bot_p1 = _FakeProc("bot1")
        learner_p1 = _FakeProc("learner1")
        with mock.patch.object(app.threading, "Thread", side_effect=_sync_thread), mock.patch.object(
            app, "try_auto_connect_adb", return_value="Connected to 127.0.0.1:5555"
        ), mock.patch.object(app.subprocess, "Popen", side_effect=[bot_p1, learner_p1]):
            dash1.start_bot()

        self.assertIs(dash1.bot_proc, bot_p1)
        self.assertIs(dash1.teach_proc, learner_p1)
        self.assertTrue(dash1._learner_started_by_bot)
        self.assertIn("Stop Learner", dash1.btn_learner.text)

        dash1.stop_bot()
        self.assertTrue(bot_p1.terminated)
        self.assertTrue(learner_p1.terminated)
        self.assertIsNone(dash1.bot_proc)
        self.assertIsNone(dash1.teach_proc)
        self.assertFalse(dash1._learner_started_by_bot)

        # Case 2: User starts Learner first, then starts & stops Bot -> Learner stays running!
        dash2 = _make_dash()
        user_learner = _FakeProc("user_learner")
        bot_p2 = _FakeProc("bot2")
        with mock.patch.object(app.subprocess, "Popen", return_value=user_learner):
            dash2.toggle_learner()
        self.assertIs(dash2.teach_proc, user_learner)
        self.assertFalse(dash2._learner_started_by_bot)

        with mock.patch.object(app.threading, "Thread", side_effect=_sync_thread), mock.patch.object(
            app, "try_auto_connect_adb", return_value="Connected to 127.0.0.1:5555"
        ), mock.patch.object(app.subprocess, "Popen", return_value=bot_p2):
            dash2.start_bot()
        self.assertIs(dash2.bot_proc, bot_p2)
        self.assertIs(dash2.teach_proc, user_learner)
        self.assertFalse(dash2._learner_started_by_bot)

        dash2.stop_bot()
        self.assertTrue(bot_p2.terminated)
        self.assertFalse(user_learner.terminated)
        self.assertIs(dash2.teach_proc, user_learner)

        # Case 3: Bot running -> Toggle Learner NEVER stops Bot
        dash3 = _make_dash()
        running_bot = _FakeProc("bot3")
        manual_learner = _FakeProc("learner3")
        dash3.bot_proc = running_bot
        with mock.patch.object(app.subprocess, "Popen", return_value=manual_learner):
            dash3.toggle_learner()
        self.assertFalse(running_bot.terminated)
        self.assertIs(dash3.bot_proc, running_bot)
        self.assertIs(dash3.teach_proc, manual_learner)


class TestAlwaysAutonomousHumanTakeoverAndCleanup(unittest.TestCase):
    def _runtime_stubs(self):
        return TestPureHelpers()._missing_runtime_module_stubs()

    def test_legacy_brain_keys_silently_dropped_on_load(self):
        extra_mods = self._runtime_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import brain_lock

            with tempfile.TemporaryDirectory() as tmpdir:
                tmp_brain = os.path.join(tmpdir, "agent_brain.json")
                tmp_default = os.path.join(tmpdir, "agent_brain.default.json")
                tmp_lock = os.path.join(tmpdir, "agent_brain.json.lock")
                with mock.patch.object(brain_lock, "BRAIN_FILE", tmp_brain), mock.patch.object(
                    brain_lock, "DEFAULT_BRAIN_FILE", tmp_default
                ), mock.patch.object(brain_lock, "LOCK_FILE", tmp_lock):
                    with open(os.path.join(app.BASE_DIR, "agent_brain.default.json"), "r", encoding="utf-8") as f:
                        legacy = json.load(f)
                    legacy["autonomy_level"] = {"builders": "shadow", "troops": "suggest"}
                    legacy["autonomy_manual_overrides"] = {"builders": True}
                    with open(tmp_brain, "w", encoding="utf-8") as f:
                        json.dump(legacy, f)

                    loaded = brain_lock.load_brain()
                    self.assertNotIn("autonomy_level", loaded)
                    self.assertNotIn("autonomy_manual_overrides", loaded)

                    saved = brain_lock.save_brain(building_deltas={"Wall": 0.5})
                    self.assertNotIn("autonomy_level", saved)
                    self.assertNotIn("autonomy_manual_overrides", saved)
                    with open(tmp_brain, "r", encoding="utf-8") as f:
                        on_disk = json.load(f)
                    self.assertNotIn("autonomy_level", on_disk)
                    self.assertNotIn("autonomy_manual_overrides", on_disk)

    def test_human_tap_pause_fallback_takeover_and_bot_activity_throttle(self):
        extra_mods = self._runtime_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import bot
            import teach_agent as ta

            with tempfile.TemporaryDirectory() as tmpdir:
                now = 1_760_000_000.0

                # 1. Fresh human tap (< 60s) -> paused; after >= 60s -> active
                ta.write_human_activity(last_human_tap_ts=now - 15.0, heartbeat_ts=now - 2.0, data_dir=tmpdir)
                paused, src = bot.should_pause_for_human_play(now=now, data_dir=tmpdir)
                self.assertTrue(paused)
                self.assertEqual(src, "human_tap")

                later = now + 50.0  # 65s after tap
                ta.write_human_activity(heartbeat_ts=later - 2.0, data_dir=tmpdir)
                paused2, src2 = bot.should_pause_for_human_play(now=later, data_dir=tmpdir)
                self.assertFalse(paused2)
                self.assertEqual(src2, "human_idle")

                # 2. Stale heartbeat (> 30s old) -> falls back to PC idle < 60s
                stale_dir = os.path.join(tmpdir, "stale")
                os.makedirs(stale_dir, exist_ok=True)
                ta.write_human_activity(last_human_tap_ts=now - 500.0, heartbeat_ts=now - 45.0, data_dir=stale_dir)
                with mock.patch.object(bot, "get_user_idle_seconds", return_value=20.0):
                    p_fb, src_fb = bot.should_pause_for_human_play(now=now, data_dir=stale_dir)
                self.assertTrue(p_fb)
                self.assertEqual(src_fb, "pc_input_fallback")

                with mock.patch.object(bot, "get_user_idle_seconds", return_value=120.0):
                    p_fb_idle, src_fb_idle = bot.should_pause_for_human_play(now=now, data_dir=stale_dir)
                self.assertFalse(p_fb_idle)
                self.assertEqual(src_fb_idle, "pc_idle")

                # 3. Missing human_activity.json -> falls back to PC idle < 60s
                empty_dir = os.path.join(tmpdir, "empty")
                os.makedirs(empty_dir, exist_ok=True)
                with mock.patch.object(bot, "get_user_idle_seconds", return_value=10.0):
                    p_miss, src_miss = bot.should_pause_for_human_play(now=now, data_dir=empty_dir)
                self.assertTrue(p_miss)
                self.assertEqual(src_miss, "pc_input_fallback")

                # 4. Mid-cycle takeover (< 5s) raises UserTookOver and blocks ADB tap/swipe
                takeover_dir = os.path.join(tmpdir, "takeover")
                os.makedirs(takeover_dir, exist_ok=True)
                ta.write_human_activity(last_human_tap_ts=now - 1.5, heartbeat_ts=now - 0.5, data_dir=takeover_dir)
                with self.assertRaises(bot.UserTookOver):
                    bot.check_human_takeover(now=now, data_dir=takeover_dir)

                agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
                agent.device = mock.MagicMock()
                agent.screen_w = 1920
                agent.screen_h = 1080
                with mock.patch.object(bot, "check_human_takeover", side_effect=bot.UserTookOver("taken over")):
                    with self.assertRaises(bot.UserTookOver):
                        agent.tap_point(500, 500)
                    with self.assertRaises(bot.UserTookOver):
                        agent.swipe_down_list()
                    with self.assertRaises(bot.UserTookOver):
                        agent.swipe_research_tree_right()
                    with self.assertRaises(bot.UserTookOver):
                        agent.swipe_research_tree_left()
                agent.device.shell.assert_not_called()

                # 5. bot_activity.json atomic write throttled to <= 1/sec
                bot.reset_bot_activity_throttle()
                self.assertTrue(bot.record_bot_tap(now=now, data_dir=tmpdir))
                self.assertFalse(bot.record_bot_tap(now=now + 0.4, data_dir=tmpdir))
                self.assertTrue(bot.record_bot_tap(now=now + 1.2, data_dir=tmpdir))
                bot_tap_ts = ta.read_bot_activity(data_dir=tmpdir)
                self.assertAlmostEqual(bot_tap_ts, now + 1.2, places=3)

    def test_bot_run_catches_user_takeover_and_resumes_with_recover_to_city(self):
        extra_mods = self._runtime_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import bot
            import brain_lock

            with tempfile.TemporaryDirectory() as tmpdir:
                tmp_brain = os.path.join(tmpdir, "agent_brain.json")
                tmp_default = os.path.join(tmpdir, "agent_brain.default.json")
                tmp_lock = os.path.join(tmpdir, "agent_brain.json.lock")
                with mock.patch.object(brain_lock, "BRAIN_FILE", tmp_brain), mock.patch.object(
                    brain_lock, "DEFAULT_BRAIN_FILE", tmp_default
                ), mock.patch.object(brain_lock, "LOCK_FILE", tmp_lock):
                    agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
                    agent.screen_w = 1920
                    agent.screen_h = 1080
                    agent.debug = False
                    agent.use_vision = False
                    agent.use_ollama_planner = False
                    agent.vision_model = "moondream"
                    agent.template_cache = {}
                    agent._cycle_matched_templates = {}
                    agent._last_march_timers = []
                    agent.current_state_id = None
                    agent.last_game_state = None
                    agent.consecutive_idle_cycles = 0
                    agent.any_template_matched_this_cycle = False
                    agent.brain = brain_lock.load_brain()

                    # Cycle 1: active -> check_buildings raises UserTookOver -> logs PAUSED & sleeps 5s
                    # Cycle 2: paused -> sleeps 5s without duplicate PAUSED log
                    # Cycle 3: active again -> logs RESUME, calls recover_to_city(), then stops via KeyboardInterrupt
                    pause_seq = [
                        (False, "human_idle"),
                        (True, "human_tap"),
                        (False, "human_idle"),
                    ]
                    sleep_calls = []

                    def _fake_sleep(secs):
                        sleep_calls.append(secs)
                        if len(sleep_calls) >= 3:
                            raise KeyboardInterrupt()

                    def _mark_healthy(*_a, **_kw):
                        agent.any_template_matched_this_cycle = True

                    with mock.patch.object(bot, "should_pause_for_human_play", side_effect=pause_seq), mock.patch.object(
                        agent, "ensure_game_foreground", return_value=True
                    ), mock.patch.object(
                        agent, "capture_state", return_value=(object(), [("Castle", "Castle", 260, 400)])
                    ), mock.patch.object(
                        agent, "clear_popups"
                    ), mock.patch.object(
                        agent, "check_city_claims", side_effect=_mark_healthy
                    ), mock.patch.object(
                        agent, "check_buildings", side_effect=[bot.UserTookOver("tap"), 60]
                    ), mock.patch.object(
                        agent, "check_military_and_hospital", return_value=60
                    ), mock.patch.object(
                        agent, "check_academy_research", return_value=60
                    ), mock.patch.object(
                        agent, "farm_world_and_gnomes", return_value=60
                    ), mock.patch.object(
                        agent, "recover_to_city", return_value=True
                    ) as m_recover, mock.patch("time.sleep", side_effect=_fake_sleep):
                        with self.assertLogs("IKAgent", level="INFO") as cm:
                            agent.run()

                    paused_lines = [m for m in cm.output if "[PAUSED] You are playing - bot stepped aside." in m]
                    resume_lines = [m for m in cm.output if "[RESUME] You stopped playing - bot is playing again." in m]
                    self.assertEqual(len(paused_lines), 1, cm.output)
                    self.assertEqual(len(resume_lines), 1, cm.output)
                    self.assertEqual(sleep_calls[:2], [5, 5])
                    m_recover.assert_called_once()

    def test_learner_ignores_bot_taps_and_adapts_capture_rate(self):
        extra_mods = self._runtime_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import bot
            import teach_agent as ta

            with tempfile.TemporaryDirectory() as tmpdir:
                now = 1_760_000_500.0
                ta.reset_ignored_bot_tap_count()
                bot.reset_bot_activity_throttle()
                bot.record_bot_tap(now=now - 0.8, data_dir=tmpdir)

                # Within 1.5s of bot tap -> ignored & counter increments
                self.assertTrue(ta.should_ignore_bot_tap(tap_ts=now, data_dir=tmpdir))
                self.assertEqual(ta.get_ignored_bot_tap_count(), 1)

                # Beyond 1.5s of bot tap -> treated as human tap
                self.assertFalse(ta.should_ignore_bot_tap(tap_ts=now + 2.0, data_dir=tmpdir))
                self.assertEqual(ta.get_ignored_bot_tap_count(), 1)

                # Adaptive capture interval: 0.7s ONLY when human tapped < 60s ago AND bot NOT tapped < 10s ago
                self.assertEqual(
                    ta.compute_frame_capture_interval(now=now, last_human_tap_ts=now - 5.0, last_bot_tap_ts=now - 20.0),
                    0.7,
                )
                # Bot tapped 4s ago -> stays at slow 3.0s rate
                self.assertEqual(
                    ta.compute_frame_capture_interval(now=now, last_human_tap_ts=now - 5.0, last_bot_tap_ts=now - 4.0),
                    3.0,
                )
                # No recent human tap (> 60s) -> slow 3.0s rate
                self.assertEqual(
                    ta.compute_frame_capture_interval(now=now, last_human_tap_ts=now - 90.0, last_bot_tap_ts=0.0),
                    3.0,
                )

    def test_data_store_log_learned_dedupe_and_diary_count(self):
        import data_store as ds
        import datetime as _dt
        import logging as _logging

        with tempfile.TemporaryDirectory() as tmpdir:
            ds.reset_learned_dedupe()
            logger = _logging.getLogger("IKTestLearned")
            now_dt = _dt.datetime(2026, 12, 15, 10, 0, 0)
            with self.assertLogs("IKTestLearned", level="INFO") as cm:
                ok1 = ds.log_learned("You upgraded Wall. Priority is now 9.5.", logger_obj=logger, now=now_dt, data_dir=tmpdir)
                ok2 = ds.log_learned("[LEARNED] You upgraded Wall. Priority is now 9.5.", logger_obj=logger, now=now_dt + _dt.timedelta(seconds=20), data_dir=tmpdir)
                ok3 = ds.log_learned("[LEARNED] You upgraded Wall. Priority is now 9.5.", logger_obj=logger, now=now_dt + _dt.timedelta(seconds=65), data_dir=tmpdir)
                ok4 = ds.log_learned("New screen seen, photo saved.", logger_obj=logger, now=now_dt + _dt.timedelta(seconds=70), data_dir=tmpdir)

            self.assertTrue(ok1)
            self.assertFalse(ok2)  # exact duplicate within 60s suppressed
            self.assertTrue(ok3)   # allowed after 60s window
            self.assertTrue(ok4)
            self.assertEqual(len(cm.output), 3)
            self.assertTrue(all("[LEARNED] " in line for line in cm.output))

            summary = ds.build_diary_summary(date_str="2026-12-15", data_dir=tmpdir)
            self.assertIn("Learned today: 3", summary)

    def test_worker_reset_brain_backs_up_before_reset(self):
        extra_mods = self._runtime_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import brain_lock

            with tempfile.TemporaryDirectory() as tmpdir:
                tmp_brain = os.path.join(tmpdir, "agent_brain.json")
                tmp_default = os.path.join(tmpdir, "agent_brain.default.json")
                tmp_lock = os.path.join(tmpdir, "agent_brain.json.lock")
                vdir = os.path.join(tmpdir, "brain_versions")
                with mock.patch.object(brain_lock, "BRAIN_FILE", tmp_brain), mock.patch.object(
                    brain_lock, "DEFAULT_BRAIN_FILE", tmp_default
                ), mock.patch.object(brain_lock, "LOCK_FILE", tmp_lock), mock.patch.object(
                    brain_lock, "BRAIN_VERSIONS_DIR", vdir
                ):
                    default_farm = brain_lock.load_brain()["building_scores"]["Farm"]
                    brain_lock.save_brain(building_deltas={"Farm": 4.0})
                    self.assertAlmostEqual(brain_lock.load_brain()["building_scores"]["Farm"], default_farm + 4.0, places=2)

                    with mock.patch("builtins.print") as m_print:
                        handled = app.dispatch_worker_mode(["--worker-reset-brain"])
                    self.assertTrue(handled)
                    versions = brain_lock.list_brain_versions()
                    self.assertEqual(len(versions), 1)
                    self.assertIn("before-reset", versions[0])
                    m_print.assert_called_with(versions[0])
                    # Brain is reset to defaults, while backup preserves the modified Farm score
                    self.assertAlmostEqual(brain_lock.load_brain()["building_scores"]["Farm"], default_farm, places=2)
                    with open(os.path.join(vdir, versions[0]), "r", encoding="utf-8") as f:
                        backup_data = json.load(f)
                    self.assertAlmostEqual(backup_data["building_scores"]["Farm"], default_farm + 4.0, places=2)

    def test_preview_html_synced_without_tools_or_mode(self):
        html_path = os.path.join(app.BASE_DIR, "preview.html")
        with open(html_path, "r", encoding="utf-8") as f:
            content = f.read()
        self.assertIn("v1.1.1", content)
        self.assertNotIn("btnAgentTools", content)
        self.assertNotIn("agentToolsModal", content)
        self.assertNotIn("btnPrivacy", content)
        self.assertNotIn("privacyModal", content)
        self.assertNotIn("Mode: Auto", content)
        self.assertNotIn("Mode: ${modeLabel}", content)
        self.assertIn(".log-learned { color: #2DD4BF; }", content)
        self.assertIn("learnerStartedByBot", content)

    def test_packaging_guard_spec_and_release_workflow_include_all_imported_modules(self):
        """Parses IK-Agent.spec and release-windows.yml Copy-Item list and fails if any top-level .py module imported by app.py, bot.py, or teach_agent.py is missing."""
        import re

        base_dir = app.BASE_DIR
        local_py_modules = {
            fname[:-3]: fname
            for fname in os.listdir(base_dir)
            if fname.endswith(".py") and os.path.isfile(os.path.join(base_dir, fname))
        }

        def _collect_local_imports(entry_files: tuple[str, ...]) -> set[str]:
            discovered: set[str] = set()
            queue = list(entry_files)
            visited: set[str] = set()
            while queue:
                fname = queue.pop(0)
                if fname in visited:
                    continue
                visited.add(fname)
                fpath = os.path.join(base_dir, fname)
                with open(fpath, "r", encoding="utf-8-sig") as fh:
                    tree = ast.parse(fh.read(), filename=fname)
                for node in ast.walk(tree):
                    mod_names: list[str] = []
                    if isinstance(node, ast.Import):
                        mod_names = [alias.name.split(".")[0] for alias in node.names]
                    elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                        mod_names = [node.module.split(".")[0]]
                    for top in mod_names:
                        mod_file = local_py_modules.get(top)
                        if not mod_file or mod_file == "app.py" or mod_file.startswith("test_"):
                            continue
                        if mod_file not in discovered:
                            discovered.add(mod_file)
                            queue.append(mod_file)
            return discovered

        required_modules = _collect_local_imports(("app.py", "bot.py", "teach_agent.py")) | {
            "bot.py",
            "teach_agent.py",
        }
        self.assertIn("data_store.py", required_modules)

        # Parse IK-Agent.spec datas = [...]
        spec_path = os.path.join(base_dir, "IK-Agent.spec")
        with open(spec_path, "r", encoding="utf-8") as fh:
            spec_tree = ast.parse(fh.read(), filename=spec_path)
        spec_datas: set[str] = set()
        for node in spec_tree.body:
            if isinstance(node, ast.Assign):
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name) and tgt.id == "datas" and isinstance(node.value, ast.List):
                        for elt in node.value.elts:
                            if isinstance(elt, ast.Tuple) and elt.elts and isinstance(elt.elts[0], ast.Constant):
                                spec_datas.add(str(elt.elts[0].value))

        missing_from_spec = sorted(required_modules - spec_datas)
        self.assertEqual(missing_from_spec, [], f"Missing from IK-Agent.spec datas: {missing_from_spec}")

        # Parse Copy-Item -Path ... -Destination $outDir in .github/workflows/release-windows.yml
        wf_path = os.path.join(base_dir, ".github", "workflows", "release-windows.yml")
        with open(wf_path, "r", encoding="utf-8") as fh:
            wf_text = fh.read()
        m = re.search(r"Copy-Item\s+-Path\s+([^\r\n]+?)\s+-Destination\s+\$outDir", wf_text)
        self.assertIsNotNone(m, "Could not locate Copy-Item -Path ... -Destination $outDir in release-windows.yml")
        workflow_copied = set(re.findall(r'"([^"]+\.py)"', m.group(1)))

        missing_from_workflow = sorted(required_modules - workflow_copied)
        self.assertEqual(
            missing_from_workflow,
            [],
            f"Missing from release-windows.yml Copy-Item list: {missing_from_workflow}",
        )

        # Also guard local build_desktop_exe.bat copy lines
        bat_path = os.path.join(base_dir, "build_desktop_exe.bat")
        with open(bat_path, "r", encoding="utf-8") as fh:
            bat_text = fh.read()
        bat_copied = set(re.findall(r'copy\s+/Y\s+([A-Za-z0-9_]+\.py)\s+"dist\\IK-Agent\\"', bat_text, re.IGNORECASE))
        missing_from_bat = sorted(required_modules - bat_copied)
        self.assertEqual(missing_from_bat, [], f"Missing from build_desktop_exe.bat: {missing_from_bat}")

    def test_footer_open_log_button_locates_and_opens_log_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            # 1. Creates today's debug log when logs folder is empty
            created = app.resolve_log_file_path(data_dir=tmpdir)
            self.assertTrue(os.path.isfile(created))
            self.assertTrue(os.path.basename(created).startswith("debug-"))

            # 2. Windows uses startfile, falling back to explorer /select,<path>
            opened_win: list[str] = []
            ok_win, detail_win = app.open_log_file_on_system(
                created, platform_name="win32", startfile_fn=lambda p: opened_win.append(p)
            )
            self.assertTrue(ok_win)
            self.assertEqual(opened_win, [os.path.abspath(created)])
            self.assertEqual(detail_win, os.path.abspath(created))

            popen_calls: list[list[str]] = []
            ok_fb, _ = app.open_log_file_on_system(
                created,
                platform_name="win32",
                startfile_fn=lambda _p: (_ for _ in ()).throw(OSError("no association")),
                popen_fn=lambda cmd: popen_calls.append(cmd),
            )
            self.assertTrue(ok_fb)
            self.assertEqual(popen_calls[-1], ["explorer", f"/select,{os.path.abspath(created)}"])

            # 3. macOS and Linux openers
            ok_mac, _ = app.open_log_file_on_system(
                created, platform_name="darwin", popen_fn=lambda cmd: popen_calls.append(cmd)
            )
            self.assertTrue(ok_mac)
            self.assertEqual(popen_calls[-1], ["open", os.path.abspath(created)])

            ok_lin, _ = app.open_log_file_on_system(
                created, platform_name="linux", popen_fn=lambda cmd: popen_calls.append(cmd)
            )
            self.assertTrue(ok_lin)
            self.assertEqual(popen_calls[-1], ["xdg-open", os.path.abspath(created)])

        # 4. Preview HTML stays 1:1 synced with footer Log button
        preview_path = os.path.join(app.BASE_DIR, "preview.html")
        with open(preview_path, "r", encoding="utf-8") as fh:
            html = fh.read()
        self.assertIn('id="btnOpenLog"', html)
        self.assertIn("btn-footer-log", html)
        self.assertIn('class="footer-tip"', html)

    def test_adb_log_sync_and_continuous_learner_button_sync(self):
        # 1. Line-by-line ADB connected detection handles exact "[ADB] already connected to 127.0.0.1:5555"
        self.assertTrue(
            app.IKAgentDashboard._is_adb_connected_message("[ADB] already connected to 127.0.0.1:5555")
        )
        self.assertTrue(
            app.IKAgentDashboard._is_adb_connected_message(
                "* daemon warning: error code ignored\nalready connected to 127.0.0.1:5555"
            )
        )
        self.assertFalse(
            app.IKAgentDashboard._is_adb_connected_message("[ADB] cannot connect to 127.0.0.1:5555: refused")
        )
        self.assertTrue(
            app.IKAgentDashboard._is_adb_disconnected_message("[ADB] cannot connect to 127.0.0.1:5555: refused")
        )

        class _FakeBtn:
            def __init__(self, text=""):
                self.text = text
                self.palette = None

            def configure(self, **kw):
                if "text" in kw:
                    self.text = kw["text"]

            def cget(self, key):
                return self.text if key == "text" else ""

            def set_palette(self, *args, **kwargs):
                self.palette = (args, kwargs)

        # 2. Appending "[ADB] already connected to 127.0.0.1:5555" in Live Logs flips ADB button green
        import collections as _col

        dash = app.IKAgentDashboard.__new__(app.IKAgentDashboard)
        dash.btn_connect_adb = _FakeBtn("Connect BlueStacks ADB")
        dash.btn_learner = _FakeBtn("👁  Start Learner")
        dash.teach_proc = None
        dash._learner_started_by_bot = False
        dash._active_log_source = "all"
        dash._active_log_level = "all"
        dash._log_buffers = {"all": _col.deque(maxlen=50), "bot": _col.deque(maxlen=50), "learner": _col.deque(maxlen=50)}
        dash._insert_log_entries = lambda _entries: None

        dash.append_log("2026-12-15 07:20:00 [ADB] already connected to 127.0.0.1:5555", source="bot")
        self.assertEqual(dash.btn_connect_adb.text, "✓  ADB Connected")
        self.assertEqual(dash.btn_connect_adb.palette[1]["fg"], "#4ADE80")

        dash.append_log("2026-12-15 07:20:05 [WATCHDOG] ADB disconnected", source="bot")
        self.assertEqual(dash.btn_connect_adb.text, "Connect BlueStacks ADB")

        # 3. Continuous Learner button sync detects running teach_agent.pid AND exited learner
        with tempfile.TemporaryDirectory() as tmpdir:
            pid_file = os.path.join(tmpdir, "teach_agent.pid")
            with open(pid_file, "w", encoding="utf-8") as fh:
                fh.write("999999")
            dash._teach_pid_file = pid_file

            with mock.patch.object(app, "_pid_is_alive", return_value=True):
                self.assertEqual(app.get_running_learner_pid(pid_file), 999999)
                self.assertTrue(dash._sync_learner_button_state())
                self.assertEqual(dash.btn_learner.text, "■  Stop Learner")

                # Clicking toggle_learner stops the external PID learner and resets button to Start Learner
                with mock.patch.object(app, "terminate_learner_pid", return_value=True) as mock_term:
                    dash._record_stop_diary_summary = lambda _lbl: None
                    dash.toggle_learner()
                    mock_term.assert_called_once_with(999999, pid_file)
                self.assertEqual(dash.btn_learner.text, "👁  Start Learner")

            with mock.patch.object(app, "_pid_is_alive", return_value=False):
                self.assertIsNone(app.get_running_learner_pid(pid_file))
                self.assertFalse(dash._sync_learner_button_state())
                self.assertEqual(dash.btn_learner.text, "👁  Start Learner")

    def test_recover_to_city_city_early_exit_ollama_cooldown_and_offline_fallback(self):
        import urllib.error as _uerr

        class _FakeFrame:
            shape = (1080, 1920, 3)
            size = 1080 * 1920 * 3

        extra_mods = self._runtime_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import bot
            import brain_lock
            import reliability as rel

            with tempfile.TemporaryDirectory() as tmpdir:
                tmp_brain = os.path.join(tmpdir, "agent_brain.json")
                tmp_default = os.path.join(tmpdir, "agent_brain.default.json")
                tmp_lock = os.path.join(tmpdir, "agent_brain.json.lock")

                agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
                agent.screen_w = 1920
                agent.screen_h = 1080
                agent.use_vision = True
                agent.vision_model = "qwen2.5vl:7b"
                agent.debug = False
                agent.template_cache = {}
                agent._cycle_matched_templates = {}
                agent.safety_guard = rel.SafetyGuard(hourly_action_cap=60, delay_enabled=False)
                agent.device = mock.MagicMock()

                frame = _FakeFrame()

                # 1. Already on City screen -> exits immediately on attempt 0 with 0 Vision calls and 0 unknown-screen photos
                with mock.patch.object(brain_lock, "BRAIN_FILE", tmp_brain), mock.patch.object(
                    brain_lock, "DEFAULT_BRAIN_FILE", tmp_default
                ), mock.patch.object(brain_lock, "LOCK_FILE", tmp_lock), mock.patch.object(
                    agent, "capture_state", return_value=(frame, [])
                ), mock.patch.object(
                    agent, "find_and_tap", return_value=False
                ), mock.patch.object(
                    agent, "is_on_city_screen", return_value=True
                ), mock.patch.object(
                    agent, "ask_ollama_vision"
                ) as mock_vis, mock.patch.object(
                    bot, "capture_event_photo_async"
                ) as mock_photo, mock.patch("time.sleep"):
                    self.assertTrue(agent.recover_to_city())
                    mock_vis.assert_not_called()
                    mock_photo.assert_not_called()

                # 2. Ollama connection refused activates offline cooldown so subsequent calls don't spam urlopen
                agent._ollama_offline_until = 0.0
                with mock.patch.object(
                    bot.cv2, "resize", return_value=frame, create=True
                ), mock.patch.object(
                    bot.cv2, "imencode", return_value=(True, b"jpgbytes"), create=True
                ), mock.patch.object(
                    bot.urllib.request, "urlopen", side_effect=_uerr.URLError("WinError 10061")
                ) as mock_open:
                    self.assertIsNone(agent.ask_ollama_vision(frame, "test"))
                    self.assertIsNone(agent.ask_ollama_vision(frame, "test again"))
                    self.assertEqual(mock_open.call_count, 1)
                    self.assertGreater(agent._ollama_offline_until, 0.0)

                # 3. Offline recovery fallback: attempt 0 taps top margin, attempt 1 sends KEYCODE_BACK and cancels Exit dialog
                shell_cmds = []
                agent.device.shell.side_effect = lambda cmd: shell_cmds.append(cmd) or ""
                capture_seq = [
                    (frame, []),  # attempt 0 screen
                    (frame, []),  # attempt 1 screen
                    (frame, [("Exit game", "Exit game", 960, 480), ("Cancel", "Cancel", 700, 620)]),  # after KEYCODE_BACK
                    (frame, []),  # attempt 2 -> now on City
                ]
                cap_idx = {"i": 0}

                def _next_cap():
                    idx = min(cap_idx["i"], len(capture_seq) - 1)
                    cap_idx["i"] += 1
                    return capture_seq[idx]

                city_checks = iter([False, False, True])
                with mock.patch.object(brain_lock, "BRAIN_FILE", tmp_brain), mock.patch.object(
                    brain_lock, "DEFAULT_BRAIN_FILE", tmp_default
                ), mock.patch.object(brain_lock, "LOCK_FILE", tmp_lock), mock.patch.object(
                    agent, "capture_state", side_effect=_next_cap
                ), mock.patch.object(
                    agent, "find_and_tap", return_value=False
                ), mock.patch.object(
                    agent, "is_on_city_screen", side_effect=lambda _s: next(city_checks, True)
                ), mock.patch.object(
                    agent, "_try_vision_memory", return_value=None
                ), mock.patch.object(
                    agent, "ask_ollama_vision", return_value=None
                ), mock.patch.object(
                    bot, "capture_event_photo_async"
                ), mock.patch.object(
                    bot, "check_human_takeover"
                ), mock.patch("time.sleep"):
                    self.assertTrue(agent.recover_to_city())
                    self.assertIn("input keyevent 4", shell_cmds)
                    self.assertTrue(any(c.startswith("input tap ") for c in shell_cmds))

    def test_hourly_cap_removed_and_hard_no_gems_enforced(self):
        class _FakeMat:
            def __init__(self, h, w):
                self.shape = (h, w, 3)

        extra_mods = self._runtime_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import bot
            import reliability as rel

            agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
            agent.screen_w = 1920
            agent.screen_h = 1080
            agent.template_cache = {}
            agent._last_ocr_items = []
            agent.device = mock.MagicMock()
            # Even if SafetyGuard were initialized with hourly_action_cap=1 and already full,
            # bot keeps active agent working without skipping taps or waiting 60s
            agent.safety_guard = rel.SafetyGuard(hourly_action_cap=1, delay_enabled=False)
            agent.safety_guard.record_action()

            screen = _FakeMat(200, 200)
            tpl = _FakeMat(20, 20)
            agent.template_cache["templates/claim_all_btn.png"] = tpl
            agent.template_cache["templates/back_arrow.png"] = tpl

            with mock.patch.object(bot, "check_human_takeover"), mock.patch.object(
                bot.cv2, "matchTemplate", return_value="res", create=True
            ), mock.patch.object(
                bot.cv2, "minMaxLoc", return_value=(0.0, 0.99, (0, 0), (50, 50)), create=True
            ):
                self.assertTrue(agent.tap_point(100, 100))
                self.assertTrue(agent.find_and_tap(screen, "templates/claim_all_btn.png"))
                self.assertTrue(agent.tap_text_ocr([("Claim", "Claim", 500, 500)], ["Claim"]))
                self.assertTrue(agent.find_and_tap(screen, "templates/back_arrow.png"))
                self.assertEqual(agent.device.shell.call_count, 4)

                # Hard no-gems rule is NEVER bypassed even when bypass_cap=True
                agent._last_ocr_items = [("Spend 100 Gems", "Spend 100 Gems", 500, 500)]
                self.assertFalse(agent.tap_point(500, 500, bypass_cap=True))
                self.assertEqual(agent.device.shell.call_count, 4)

    def test_city_claims_blocks_repair_help_gates_daily_and_stops_stuck_gift_loop(self):
        extra_mods = self._runtime_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import bot
            import reliability as rel

            agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
            agent.screen_w = 1920
            agent.screen_h = 1080
            agent.template_cache = {}
            agent._cycle_matched_templates = {}
            agent.any_template_matched_this_cycle = False
            agent._due_daily_tasks = ["daily_reset_claims"]
            agent.safety_guard = rel.SafetyGuard(hourly_action_cap=60, delay_enabled=False)

            mock_sched = mock.MagicMock()
            agent.daily_scheduler = mock_sched

            # 1. "Repair Help" at (1641, 119) is filtered out and daily scheduler is NOT marked complete
            tapped_ocr = []
            with mock.patch.object(agent, "find_and_tap", return_value=False), mock.patch.object(
                agent, "tap_text_ocr", side_effect=lambda items, words, *_a, **_kw: tapped_ocr.append(items) or False
            ), mock.patch.object(agent, "claim_alliance_gifts", return_value=0), mock.patch.object(
                agent, "claim_missions_and_chests", return_value=0
            ), mock.patch.object(agent, "claim_free_summon", return_value=0), mock.patch.object(
                agent, "check_dragon_upgrade", return_value=0
            ), mock.patch("time.sleep"):
                agent.check_city_claims(None, [("Repair Help", "Repair Help", 1641, 119)])
                self.assertEqual(tapped_ocr, [[]])
                mock_sched.mark_all_completed.assert_not_called()
                self.assertEqual(agent._due_daily_tasks, ["daily_reset_claims"])

            # 2. Alliance gifts stops repeated claim_btn.png taps when screen/OCR is unchanged
            static_ocr = [("Claim", "Claim", 1456, 301), ("Activity", "Activity", 409, 384)]
            claim_taps = {"count": 0}

            def _fake_gift_tap(_s, tpl, *_a, **_kw):
                if tpl == "templates/alliance_gifts_icon.png":
                    return True
                if tpl == "templates/claim_btn.png":
                    claim_taps["count"] += 1
                    return True
                return False

            with mock.patch.object(agent, "capture_state", return_value=(None, static_ocr)), mock.patch.object(
                agent, "find_and_tap", side_effect=_fake_gift_tap
            ), mock.patch.object(agent, "tap_text_ocr", return_value=False), mock.patch.object(
                agent, "is_on_city_screen", return_value=True
            ), mock.patch("time.sleep"):
                claimed = agent.claim_alliance_gifts(None, static_ocr)
                # Only 1 tap per tab (Activity + Golden = 2 total) instead of 6+6 = 12 repeated taps
                self.assertEqual(claimed, 2)
                self.assertEqual(claim_taps["count"], 2)


    def test_close_btn_blue_template_matches_and_dismisses_popup(self):
        class _FakeMat:
            def __init__(self, h, w):
                self.shape = (h, w, 3)

        tpl_path = os.path.join(app.BASE_DIR, "templates", "close_btn_blue.png")
        self.assertTrue(os.path.exists(tpl_path))
        with open(tpl_path, "rb") as f:
            self.assertEqual(f.read(8), b"\x89PNG\r\n\x1a\n")

        with mock.patch.dict(sys.modules, self._runtime_stubs()):
            import bot

            frame = _FakeMat(1080, 1920)
            tpl_classic = _FakeMat(40, 40)
            tpl_blue = _FakeMat(40, 40)

            agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
            agent.screen_w = 1920
            agent.screen_h = 1080
            agent.template_cache = {
                "templates/close_btn.png": tpl_classic,
                "templates/close_btn_blue.png": tpl_blue,
            }
            agent._last_ocr_items = []
            agent.device = mock.MagicMock()

            def _fake_match(_scr, tpl, *_a):
                return "MATCH_BLUE" if tpl is tpl_blue else "NO_MATCH"

            def _fake_minmax(res):
                if res == "MATCH_BLUE":
                    return (0.0, 0.99, (0, 0), (1532, 70))
                return (0.0, 0.25, (0, 0), (0, 0))

            def _fake_where(cond):
                return ([70], [1532]) if cond is True else ([], [])

            with mock.patch.object(bot, "check_human_takeover"), mock.patch.object(
                bot, "record_bot_tap"
            ), mock.patch.object(
                bot.cv2, "matchTemplate", side_effect=_fake_match, create=True
            ), mock.patch.object(
                bot.cv2, "minMaxLoc", side_effect=_fake_minmax, create=True
            ), mock.patch.object(
                bot.np, "where", side_effect=_fake_where, create=True
            ), mock.patch("time.sleep"):
                with mock.patch.object(bot.cv2, "matchTemplate", side_effect=lambda _s, t, *_a: t is tpl_blue, create=True):
                    self.assertTrue(agent.has_any_close_button(frame))
                tapped = agent.find_and_tap(frame, "templates/close_btn.png")
            self.assertTrue(tapped)
            agent.device.shell.assert_called_once()

    def test_freeze_recovery_uses_ollama_ai_even_during_cooldown_and_restarts_when_stuck(self):
        class _FakeMat:
            def __init__(self, h, w):
                self.shape = (h, w, 3)

        with mock.patch.dict(sys.modules, self._runtime_stubs()):
            import bot

            frame_a = _FakeMat(1080, 1920)
            frame_b = _FakeMat(720, 1280)  # Different shape -> frames changed
            ocr_stuck = [("Reconnect", "Reconnect", 960, 540)]

            agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
            agent.screen_w = 1920
            agent.screen_h = 1080
            agent.use_vision = True
            agent.vision_model = "moondream"
            agent.brain = {"vision_memory": {}}
            agent.device = mock.MagicMock()
            agent._ollama_offline_until = time.time() + 180.0
            agent._same_screen_count = 3

            # Case A: Ollama AI tap unfreezes screen (even while offline cooldown was active)
            with mock.patch.object(agent, "_refresh_ollama_availability"), mock.patch.object(
                agent,
                "ask_ollama_vision",
                return_value={"screen_state": "Frozen Banner", "action": "tap", "button_text": "Reconnect", "scaled_x": 960, "scaled_y": 540},
            ) as m_vision, mock.patch.object(
                agent, "_invoke_tap_text_ocr", return_value=True
            ), mock.patch.object(
                agent, "_remember_vision_recovery"
            ), mock.patch.object(
                agent, "capture_state", return_value=(frame_b, [("Castle", "Castle", 200, 200)])
            ), mock.patch("time.sleep"):
                self.assertTrue(agent._recover_from_freeze(frame_a, ocr_stuck))
                self.assertEqual(agent._same_screen_count, 0)
                self.assertTrue(m_vision.call_args.kwargs.get("force"))

            # Case B: Stuck screen stays frozen after AI, templates, and KEYCODE_BACK -> restarts game
            agent._same_screen_count = 3
            agent._last_cycle_frame = frame_a
            agent._last_cycle_ocr = list(ocr_stuck)
            with mock.patch.object(agent, "_refresh_ollama_availability"), mock.patch.object(
                agent, "ask_ollama_vision", return_value=None
            ), mock.patch.object(
                agent, "find_and_tap", return_value=False
            ), mock.patch.object(
                agent, "capture_state", return_value=(frame_a, ocr_stuck)
            ), mock.patch.object(
                agent, "ensure_game_foreground", return_value=True
            ) as m_fg, mock.patch.object(
                bot, "record_bot_tap"
            ), mock.patch.object(
                bot, "diary"
            ), mock.patch("time.sleep"):
                self.assertTrue(agent._recover_from_freeze(frame_a, ocr_stuck))
                agent.device.shell.assert_any_call("input keyevent 4")
                agent.device.shell.assert_any_call(f"am force-stop {bot.GAME_PACKAGE}")
                m_fg.assert_called_once()
                self.assertEqual(agent._same_screen_count, 0)

    def test_24_7_mode_defaults_never_stop_and_watchdog_auto_restarts(self):
        with mock.patch.dict(sys.modules, self._runtime_stubs()):
            import bot
            import planner as pl
            import reliability as rel

            with tempfile.TemporaryDirectory() as tmpdir:
                cfg_path = os.path.join(tmpdir, "launcher_config.json")
                self.assertFalse(rel.read_reliability_config(cfg_path)["stop_on_repeated_failure"])
                self.assertFalse(app.load_launcher_config(cfg_path)["stop_on_repeated_failure"])
                self.assertTrue(pl.read_planner_config(cfg_path)["use_ollama_planner"])
                self.assertTrue(app.load_launcher_config(cfg_path)["use_ollama_planner"])

            # Verify bot.run() escalates to freeze restart under 24/7 (cb.enabled=False) instead of stopping
            agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
            agent.screen_w = 1920
            agent.screen_h = 1080
            agent.brain = {"stats": {"cycles": 0}, "telemetry": {}}
            agent.use_vision = True
            agent.use_ollama_planner = True
            agent.any_template_matched_this_cycle = False
            agent.consecutive_idle_cycles = 0
            agent._last_progress_ts = time.time()
            agent._same_screen_count = 0
            agent._last_full_task_restore_ts = time.time()
            agent._stopped_by_circuit_breaker = False
            agent._cycle_matched_templates = {}

            cb = rel.CircuitBreaker(max_failed_recoveries=2, enabled=False)
            cycle_counter = {"n": 0}

            def _fake_sleep(sec):
                cycle_counter["n"] += 1
                if cycle_counter["n"] >= 3:
                    raise KeyboardInterrupt()

            class _FakeMat:
                shape = (1080, 1920, 3)

            def _fake_recover():
                cycle_counter["n"] += 1
                if cycle_counter["n"] >= 3:
                    raise KeyboardInterrupt()
                return False

            with contextlib.ExitStack() as stack:
                stack.enter_context(mock.patch.object(agent, "_sync_reliability_settings", return_value={"stuck_alert_minutes": 30}))
                stack.enter_context(mock.patch.object(bot, "load_brain", return_value={"stats": {"cycles": 0}, "telemetry": {}}))
                stack.enter_context(mock.patch.object(bot, "save_brain", return_value={"stats": {"cycles": 1}, "telemetry": {}}))
                stack.enter_context(mock.patch.object(bot, "should_pause_for_human_play", return_value=(False, "")))
                m_guard = stack.enter_context(mock.patch.object(agent, "_get_safety_guard"))
                stack.enter_context(mock.patch.object(agent, "ensure_game_foreground", return_value=True))
                stack.enter_context(mock.patch.object(agent, "_refresh_ollama_availability"))
                m_sched = stack.enter_context(mock.patch.object(agent, "_get_daily_scheduler"))
                stack.enter_context(mock.patch.object(agent, "capture_state", return_value=(_FakeMat(), [("Unknown", "Unknown", 500, 500)])))
                stack.enter_context(mock.patch.object(agent, "clear_popups"))
                stack.enter_context(mock.patch.object(bot, "build_game_state", return_value=mock.MagicMock(screen_type="unknown")))
                stack.enter_context(mock.patch.object(agent, "_telemetry_log_state", return_value=1))
                stack.enter_context(mock.patch.object(agent, "select_planner_stage_order", return_value=([], None)))
                stack.enter_context(mock.patch.object(agent, "_probe_screen_hud_templates", return_value=False))
                stack.enter_context(mock.patch.object(agent, "_get_circuit_breaker", return_value=cb))
                stack.enter_context(mock.patch.object(agent, "_get_alert_manager", return_value=mock.MagicMock()))
                stack.enter_context(mock.patch.object(agent, "recover_to_city", side_effect=_fake_recover))
                m_freeze = stack.enter_context(mock.patch.object(agent, "_recover_from_freeze", return_value=True))
                stack.enter_context(mock.patch.object(bot, "capture_event_photo_async"))
                stack.enter_context(mock.patch.object(bot, "log_learned"))
                stack.enter_context(mock.patch.object(bot, "diary"))
                stack.enter_context(mock.patch.object(bot, "append_diary_summary"))
                stack.enter_context(mock.patch("time.sleep", side_effect=_fake_sleep))
                m_guard.return_value.can_perform_action.return_value = (True, 0, 60)
                m_guard.return_value.check_tap_safe.return_value = (True, "")
                m_sched.return_value.refresh_schedule.return_value = {"reset_key": "2026-01-01", "due_tasks": [], "reset_occurred": False}
                agent.run()

            self.assertFalse(agent._stopped_by_circuit_breaker)
            m_freeze.assert_called_with(mock.ANY, mock.ANY, force_restart=True)

        # Verify app.IKAgentDashboard watchdog restarts unexpected exits, but not manual stop_bot()
        dash = app.IKAgentDashboard.__new__(app.IKAgentDashboard)
        dash._closing = False
        dash._poll_tick = 1
        dash._env_ready = False
        dash._current_debug_log_path = os.path.join(app.BASE_DIR, "ik_agent.log")
        dash.log_pos = 0
        dash.teach_log_pos = 0
        dash._bot_wanted_running = True
        dash._auto_restart_pending = False
        dash._starting_bot = False
        dash.root = mock.MagicMock()
        dash.teach_proc = None
        dash.adb_ready = True
        dash.status_logs = []
        exited_proc = mock.MagicMock()
        exited_proc.poll.return_value = 1
        exited_proc.returncode = 1
        dash.bot_proc = exited_proc

        scheduled = []
        with mock.patch.object(dash, "_resolve_debug_log_path", return_value=dash._current_debug_log_path), mock.patch.object(
            dash, "_tail_log_file"
        ), mock.patch.object(
            dash, "_has_active_cooldowns", return_value=False
        ), mock.patch.object(
            dash, "_set_bot_button_running"
        ), mock.patch.object(
            dash, "_set_badge"
        ), mock.patch.object(
            dash, "append_log", side_effect=lambda msg: dash.status_logs.append(msg)
        ), mock.patch.object(
            dash, "_sync_learner_button_state"
        ), mock.patch.object(
            dash, "_safe_after", side_effect=lambda ms, fn: scheduled.append((ms, fn))
        ):
            dash._poll_status_and_logs()

        self.assertTrue(any("[WATCHDOG]" in msg for msg in dash.status_logs))
        self.assertIn((5000, dash._watchdog_restart_bot), scheduled)
        with mock.patch.object(dash, "start_bot") as m_start, mock.patch.object(
            dash, "_set_badge"
        ), mock.patch.object(
            dash, "_set_bot_button_running"
        ), mock.patch.object(
            dash, "append_log"
        ):
            dash._watchdog_restart_bot()
            m_start.assert_called_once()
            dash.stop_bot()
            self.assertFalse(dash._bot_wanted_running)
            dash._watchdog_restart_bot()
            m_start.assert_called_once()

    def test_interruptible_sleep_60s_restore_and_5min_full_task_restore(self):
        with mock.patch.dict(sys.modules, self._runtime_stubs()):
            import bot

            self.assertEqual(bot.HUMAN_PAUSE_WINDOW_SECONDS, 60.0)
            self.assertEqual(bot.TASK_RESTORE_INTERVAL_SECONDS, 300)

            agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
            agent._was_paused_for_human = False

            with mock.patch.object(
                bot, "should_pause_for_human_play", return_value=(True, "Human tap")
            ), mock.patch("time.sleep") as m_sleep:
                self.assertTrue(agent._interruptible_sleep(300))
                self.assertTrue(agent._was_paused_for_human)
                m_sleep.assert_called_once_with(5.0)

            # Verify 5-minute full task restore runs all 5 stages and caps sleep to 300s
            agent2 = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
            agent2.screen_w = 1920
            agent2.screen_h = 1080
            agent2.brain = {"stats": {"cycles": 0}, "telemetry": {}}
            agent2.use_vision = True
            agent2.use_ollama_planner = True
            agent2.any_template_matched_this_cycle = True
            agent2.consecutive_idle_cycles = 0
            agent2._last_progress_ts = time.time()
            agent2._last_full_task_restore_ts = 0.0
            agent2._cycle_matched_templates = {}

            ran_stages = []
            sleep_kwargs = {}

            def _stop_after_sleep(sec):
                raise KeyboardInterrupt()

            def _fake_wakeup(**kwargs):
                sleep_kwargs.update(kwargs)
                return 300.0, None, "none"

            def _mark_stage(name):
                agent2.any_template_matched_this_cycle = True
                ran_stages.append(name)
                return None

            with contextlib.ExitStack() as stack:
                stack.enter_context(mock.patch.object(agent2, "_sync_reliability_settings", return_value={"stuck_alert_minutes": 30}))
                stack.enter_context(mock.patch.object(bot, "load_brain", return_value={"stats": {"cycles": 0}, "telemetry": {}}))
                stack.enter_context(mock.patch.object(bot, "save_brain", return_value={"stats": {"cycles": 1}, "telemetry": {}}))
                stack.enter_context(mock.patch.object(bot, "should_pause_for_human_play", return_value=(False, "")))
                m_guard = stack.enter_context(mock.patch.object(agent2, "_get_safety_guard"))
                stack.enter_context(mock.patch.object(agent2, "ensure_game_foreground", return_value=True))
                stack.enter_context(mock.patch.object(agent2, "_refresh_ollama_availability"))
                m_sched = stack.enter_context(mock.patch.object(agent2, "_get_daily_scheduler"))
                stack.enter_context(mock.patch.object(agent2, "capture_state", return_value=(None, [("Castle", "Castle", 200, 200)])))
                stack.enter_context(mock.patch.object(agent2, "clear_popups"))
                stack.enter_context(mock.patch.object(bot, "build_game_state", return_value=mock.MagicMock(screen_type="city")))
                stack.enter_context(mock.patch.object(agent2, "_telemetry_log_state", return_value=1))
                stack.enter_context(mock.patch.object(agent2, "select_planner_stage_order", return_value=(["city_claims"], None)))
                stack.enter_context(mock.patch.object(agent2, "check_city_claims", side_effect=lambda *_a: _mark_stage("city_claims")))
                stack.enter_context(mock.patch.object(agent2, "check_buildings", side_effect=lambda *_a: _mark_stage("buildings")))
                stack.enter_context(mock.patch.object(agent2, "check_military_and_hospital", side_effect=lambda *_a: _mark_stage("military")))
                stack.enter_context(mock.patch.object(agent2, "check_academy_research", side_effect=lambda *_a: _mark_stage("research")))
                stack.enter_context(mock.patch.object(agent2, "farm_world_and_gnomes", side_effect=lambda *_a: _mark_stage("world")))
                stack.enter_context(mock.patch.object(agent2, "_probe_screen_hud_templates", return_value=True))
                stack.enter_context(mock.patch.object(agent2, "_get_circuit_breaker", return_value=mock.MagicMock()))
                stack.enter_context(mock.patch.object(agent2, "_get_alert_manager", return_value=mock.MagicMock()))
                stack.enter_context(mock.patch.object(bot, "compute_wakeup_sleep", side_effect=_fake_wakeup))
                stack.enter_context(mock.patch.object(agent2, "_interruptible_sleep", side_effect=_stop_after_sleep))
                stack.enter_context(mock.patch.object(bot, "detect_and_store_skills_from_history"))
                stack.enter_context(mock.patch.object(bot, "reflect_daily"))
                stack.enter_context(mock.patch.object(bot, "diary"))
                stack.enter_context(mock.patch.object(bot, "append_diary_summary"))
                m_guard.return_value.can_perform_action.return_value = (True, 0, 60)
                m_guard.return_value.check_tap_safe.return_value = (True, "")
                m_sched.return_value.refresh_schedule.return_value = {"reset_key": "2026-01-01", "due_tasks": [], "reset_occurred": False}
                agent2.run()

            self.assertEqual(ran_stages, ["city_claims", "buildings", "military", "research", "world"])
            self.assertEqual(sleep_kwargs.get("max_sleep"), 300)
            self.assertEqual(sleep_kwargs.get("fallback_sleep"), 300)

    def test_ollama_default_enabled_and_model_discovery(self):
        with mock.patch.dict(sys.modules, self._runtime_stubs()):
            import bot
            import planner as pl

            fake_tags = json.dumps({"models": [{"name": "llava:latest"}, {"name": "qwen2.5:7b"}]}).encode("utf-8")

            class _FakeResp:
                def __enter__(self):
                    return self

                def __exit__(self, *_a):
                    return False

                def read(self):
                    return fake_tags

            with mock.patch("urllib.request.urlopen", return_value=_FakeResp()):
                online, best, all_models = pl.discover_installed_ollama_model("moondream", prefer_vision=True)
                self.assertTrue(online)
                self.assertEqual(best, "llava:latest")
                self.assertEqual(all_models, ["llava:latest", "qwen2.5:7b"])

            agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
            agent.use_ollama_planner = None
            with mock.patch.object(bot, "read_planner_config", return_value={"use_ollama_planner": True, "model": "moondream"}):
                self.assertTrue(agent.is_ollama_planner_enabled())
            agent.use_ollama_planner = False
            self.assertFalse(agent.is_ollama_planner_enabled())

    def test_log_fixes_cap_240_startup_offline_and_ollama_autostart(self):
        import shutil
        import urllib.error as _uerr

        with mock.patch.dict(sys.modules, self._runtime_stubs()):
            import bot
            import brain_lock
            import planner as pl
            import reliability as rel

            # 1. Hourly action cap removed (0 = unlimited even with legacy config) & shorter 20s planner timeout
            self.assertEqual(rel.DEFAULT_HOURLY_ACTION_CAP, 0)
            self.assertEqual(pl.DEFAULT_PLANNER_TIMEOUT, 20.0)
            with tempfile.TemporaryDirectory() as tmpdir:
                cfg_path = os.path.join(tmpdir, "launcher_config.json")
                with open(cfg_path, "w", encoding="utf-8") as f:
                    json.dump({"hourly_action_cap": 60}, f)
                self.assertEqual(rel.read_reliability_config(cfg_path)["hourly_action_cap"], 0)
                self.assertEqual(app.load_launcher_config(cfg_path)["hourly_action_cap"], 0)

                sync_agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
                with mock.patch.object(bot, "read_reliability_config", return_value=rel.read_reliability_config(cfg_path)):
                    sync_agent._sync_reliability_settings()
                self.assertEqual(sync_agent.safety_guard.hourly_action_cap, 0)

            # 2. Safe __init__ when AdbClient.devices() fails during BlueStacks cold boot
            with tempfile.TemporaryDirectory() as tmpdir:
                tmp_brain = os.path.join(tmpdir, "agent_brain.json")
                tmp_default = os.path.join(tmpdir, "agent_brain.default.json")
                tmp_lock = os.path.join(tmpdir, "agent_brain.json.lock")
                shutil.copyfile(os.path.join(app.BASE_DIR, "agent_brain.default.json"), tmp_default)
                with contextlib.ExitStack() as stack:
                    stack.enter_context(mock.patch.object(brain_lock, "BRAIN_FILE", tmp_brain))
                    stack.enter_context(mock.patch.object(brain_lock, "DEFAULT_BRAIN_FILE", tmp_default))
                    stack.enter_context(mock.patch.object(brain_lock, "LOCK_FILE", tmp_lock))
                    stack.enter_context(mock.patch.object(bot, "RapidOCR", return_value=mock.MagicMock()))
                    stack.enter_context(mock.patch.object(bot, "AdbClient", side_effect=RuntimeError("ADB server not running")))
                    stack.enter_context(mock.patch.object(bot, "diary"))
                    stack.enter_context(mock.patch.object(bot, "archive_old_days"))
                    stack.enter_context(mock.patch.object(bot, "check_photos_folder_size_warning"))
                    m_wd = stack.enter_context(mock.patch.object(bot, "WatchdogManager"))
                    m_wd.return_value.ensure_bluestacks_running.return_value = (True, "bluestacks_launched")
                    m_wd.return_value.reconnect_adb.return_value = (None, "adb_reconnect_failed")
                    stack.enter_context(mock.patch("time.sleep"))

                    agent_boot = bot.IKAutomationAgent()
                    self.assertIsNone(agent_boot.device)

            # 3. ensure_ollama_running auto-starts ollama serve once per cooldown
            pl._LAST_OLLAMA_LAUNCH_AT = 0.0
            spawned = []
            self.assertTrue(
                pl.ensure_ollama_running(
                    now=1000.0,
                    which_fn=lambda name: r"C:\Ollama\ollama.exe" if name == "ollama" else None,
                    popen_fn=lambda cmd, **_kw: spawned.append(cmd) or mock.MagicMock(),
                    os_name="nt",
                )
            )
            self.assertEqual(spawned, [[r"C:\Ollama\ollama.exe", "serve"]])
            # Second call inside cooldown does not double-spawn
            self.assertFalse(
                pl.ensure_ollama_running(
                    now=1020.0,
                    which_fn=lambda name: r"C:\Ollama\ollama.exe",
                    popen_fn=lambda cmd, **_kw: spawned.append(cmd),
                )
            )

            # 4. WinError 10061 fast-skips for 25s even under force=True & triggers auto-start
            class _FakeFrame:
                shape = (1080, 1920, 3)

            agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
            agent.use_vision = True
            agent.vision_model = "moondream"
            agent._ollama_offline_until = 0.0
            agent._last_ollama_conn_refused_at = 0.0
            with mock.patch.object(bot.cv2, "resize", return_value=_FakeFrame(), create=True), mock.patch.object(
                bot.cv2, "imencode", return_value=(True, b"jpg"), create=True
            ), mock.patch.object(
                bot.urllib.request, "urlopen", side_effect=_uerr.URLError("WinError 10061 connection refused")
            ) as m_open, mock.patch.object(bot, "ensure_ollama_running") as m_start_ol:
                self.assertIsNone(agent.ask_ollama_vision(_FakeFrame(), "freeze check", force=True))
                self.assertIsNone(agent.ask_ollama_vision(_FakeFrame(), "freeze check 2", force=True))
                self.assertEqual(m_open.call_count, 1)
                m_start_ol.assert_called_once()

            # 5. Offline planner fast-skips plan_next_action during offline cooldown
            agent.brain = {"building_scores": {"Castle": 10.0}, "task_scores": {}, "cooldowns": {}}
            agent.use_ollama_planner = True
            agent._ollama_offline_until = time.time() + 120.0
            with mock.patch.object(agent, "_refresh_ollama_availability", return_value=False), mock.patch.object(
                bot, "enumerate_legal_actions", return_value=[{"id": "upgrade:Castle", "type": "builders", "target": "Castle", "est_seconds": 100, "cost_summary": "0"}]
            ), mock.patch.object(bot, "plan_next_action") as m_plan:
                plan, decision = agent.select_planner_stage_order(None, base_plan=["city_claims", "buildings", "world"])
                m_plan.assert_not_called()
                self.assertEqual(decision["fallback_reason"], "ollama_offline_cooldown")
                self.assertEqual(plan[1], "buildings")

    def test_error_code_guide_catalog_matching_and_preview_sync(self):
        codes = {item["code"]: item for item in app.ERROR_CODE_GUIDE}
        for required in ("Code 1", "Code 2", "Code 130", "WinError 10061", "TIMED OUT", "ADB Offline", "Logged Out"):
            self.assertIn(required, codes)
            self.assertTrue(codes[required]["meaning"])
            self.assertTrue(codes[required]["fix"])

        sample_entries = [
            ("2026-12-16 23:00:56 [WARNING] Farming Bot exited with code 1.", "warning"),
            ("2026-12-16 23:11:43 [ERROR] Ollama HTTP error: WinError 10061", "error"),
            ("2026-12-16 23:12:00 [INFO] Normal city idle heartbeat", "info"),
        ]
        matched = app.match_error_guide_codes(sample_entries)
        self.assertIn("Code 1", matched)
        self.assertIn("WinError 10061", matched)
        self.assertNotIn("Code 2", matched)

        with open(os.path.join(app.BASE_DIR, "preview.html"), "r", encoding="utf-8") as fh:
            preview_src = fh.read()
        for token in (
            'id="errorGuidePanel"',
            'id="errorGuideList"',
            "has-error-guide",
            "ERROR_CODE_GUIDE",
            "Code 1",
            "WinError 10061",
            "grid-column: 1;",
            "grid-column: 2;",
        ):
            self.assertIn(token, preview_src)

    def test_building_management_static_time_needed_and_ocr_buttons_and_synonyms(self):
        extra_mods = self._runtime_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import bot
            import brain_lock

            # 1. Synonyms & UI noise rejection obey GEMINI.md Rule #1
            self.assertEqual(brain_lock.normalize_building_name("Lumber Mill"), "Sawmill")
            self.assertEqual(brain_lock.normalize_building_name("Lumber Mill Lv.9"), "Sawmill")
            self.assertEqual(brain_lock.normalize_building_name("Castle Lv.10"), "Castle")
            self.assertIsNone(brain_lock.normalize_building_name("Time needed: 14:27:47"))
            self.assertIsNone(brain_lock.normalize_building_name("Upgrade Now"))
            self.assertIsNone(brain_lock.normalize_building_name("Wishing Fountain"))
            self.assertEqual(brain_lock.normalize_extra_building_name("Wishing Fountain"), "Wishing Fountain")

            # 2. Synthetic Building Management frame (Castle portrait has green grass, rows show 'Time needed')
            w, h = 1000, 560
            bg = (140, 88, 35)
            green_grass = (55, 200, 75)
            frame = [[bg for _ in range(w)] for _ in range(h)]
            # Green courtyard inside Castle portrait (< 0.145 * w = 145px) must NOT trigger green progress bar
            for yy in range(85, 130):
                for xx in range(35, 120):
                    frame[yy][xx] = green_grass

            agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
            agent.screen_w = w
            agent.screen_h = h
            agent.template_cache = {}

            ocr_items = [
                # Row 1: Castle Lv 10 + Time needed + Upgrade Now (0.735w) + Upgrade (0.885w)
                ("Castle", "Castle", 190, 85),
                ("Time needed", "Time needed: 14:27:47", 240, 125),
                ("Upgrade Now", "Upgrade Now", 735, 105),
                ("Upgrade", "Upgrade", 885, 105),
                # Row 2: Wishing Fountain Lv 3
                ("Wishing Fountain", "Wishing Fountain", 235, 215),
                ("Time needed", "Time needed: 00:04:08", 240, 255),
                ("Upgrade Now", "Upgrade Now", 735, 235),
                ("Upgrade", "Upgrade", 885, 235),
                # Row 3: Lumber Mill #1
                ("Lumber Mill", "Lumber Mill", 210, 345),
                ("Time needed:", "Time needed:", 200, 385),
                ("", "00:20:40", 295, 385),
                ("Upgrade Now", "Upgrade Now", 735, 365),
                ("Upgrade", "Upgrade", 885, 365),
                # Row 4: Lumber Mill #2
                ("Lumber Mill", "Lumber Mill", 210, 475),
                ("Time needed: 00:20:40", "Time needed: 00:20:40", 240, 515),
                ("Upgrade Now", "Upgrade Now", 735, 495),
                ("Upgrade", "Upgrade", 885, 495),
            ]

            self.assertFalse(agent.has_green_progress_bar(frame, 240, 125, w, h))

            # Even when template match returns [] (e.g. scaled emulator resolution), OCR fallback finds ONLY the 4 blue Upgrade buttons
            with mock.patch.object(agent, "find_all_matches", return_value=[]):
                btns = agent.find_building_upgrade_buttons(frame, ocr_items)
            self.assertEqual(btns, [(885, 105), (885, 235), (885, 365), (885, 495)])

            # Zero false timers captured from 'Time needed'; idle whitelisted rows reported to clear stale timers
            active_timers, idle_buildings = agent.extract_row_timers(frame, ocr_items, upgrade_buttons=btns)
            self.assertEqual(active_timers, {})
            self.assertIn("Castle", idle_buildings)
            self.assertIn("Sawmill", idle_buildings)
            self.assertEqual(agent.extract_active_screen_timers(frame, ocr_items, idle_button_points=btns), [])

            # Row identification maps Lumber Mill -> Sawmill & Wishing Fountain (when include_extra=True)
            self.assertEqual(agent.identify_building_for_button(ocr_items, 105, include_extra=True), "Castle")
            self.assertEqual(agent.identify_building_for_button(ocr_items, 235, include_extra=True), "Wishing Fountain")
            self.assertEqual(agent.identify_building_for_button(ocr_items, 365, include_extra=True), "Sawmill")
            self.assertEqual(agent.identify_building_for_button(ocr_items, 495, include_extra=True), "Sawmill")

    def test_building_management_below_castle_first_and_dynamic_builders(self):
        extra_mods = self._runtime_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import bot
            import brain_lock

            w, h = 1920, 1080
            bg = (48, 56, 68)
            frame = [[bg for _ in range(w)] for _ in range(h)]

            def _make_page0(upgraded_rows: set[str]):
                ocr = [
                    ("Castle", "Castle", 350, 180),
                    ("Time needed: 14:27:47", "Time needed: 14:27:47", 450, 240),
                    ("Upgrade Now", "Upgrade Now", 1410, 200),
                    ("Upgrade", "Upgrade", 1700, 200),
                ]
                rows_spec = [
                    ("row2", "Wishing Fountain", "00:04:08", 385, 445),
                    ("row3", "Lumber Mill", "00:20:40", 585, 645),
                    ("row4", "Lumber Mill", "00:20:40", 785, 845),
                ]
                for key, label, dur, y_name, y_time in rows_spec:
                    ocr.append((label, label, 350, y_name))
                    if key in upgraded_rows:
                        ocr.append(("", dur, 950, y_time))
                        ocr.append(("Free", "Free", 1700, y_name + 20))
                    else:
                        ocr.append(("Time needed: " + dur, "Time needed: " + dur, 450, y_time))
                        ocr.append(("Upgrade Now", "Upgrade Now", 1410, y_name + 20))
                        ocr.append(("Upgrade", "Upgrade", 1700, y_name + 20))
                return ocr

            with tempfile.TemporaryDirectory() as tmpdir:
                tmp_brain = os.path.join(tmpdir, "agent_brain.json")
                tmp_default = os.path.join(tmpdir, "agent_brain.default.json")
                tmp_lock = os.path.join(tmpdir, "agent_brain.json.lock")

                # Case A: 3 builders free -> upgrades Wishing Fountain -> Lumber Mill #1 -> Lumber Mill #2 (below Castle, Line 2 -> bottom)
                with mock.patch.object(brain_lock, "BRAIN_FILE", tmp_brain), mock.patch.object(
                    brain_lock, "DEFAULT_BRAIN_FILE", tmp_default
                ), mock.patch.object(brain_lock, "LOCK_FILE", tmp_lock), mock.patch("time.sleep"):
                    # Seed a bogus Castle timer that should be auto-cleared
                    brain_lock.save_brain(active_timers_update={"Castle": 52067})

                    agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
                    agent.screen_w = w
                    agent.screen_h = h
                    agent.debug = False
                    agent.use_vision = False
                    agent.template_cache = {}
                    agent.brain = brain_lock.load_brain()

                    upgraded_state: set[str] = set()
                    tapped_targets: list[tuple[int, int]] = []

                    def _cap_case_a():
                        return frame, _make_page0(upgraded_state)

                    def _tap_case_a(tx, ty):
                        tapped_targets.append((tx, ty))
                        if abs(ty - 405) <= 40:
                            upgraded_state.add("row2")
                        elif abs(ty - 605) <= 40:
                            upgraded_state.add("row3")
                        elif abs(ty - 805) <= 40:
                            upgraded_state.add("row4")
                        return True

                    def _find_tap_case_a(_s, tpl):
                        return "builder_menu" in tpl

                    def _eval_case_a(before_s, before_o, before_b, target_y):
                        after_s, after_o = _cap_case_a()
                        return "verified", after_s, after_o

                    with mock.patch.object(agent, "find_and_tap", side_effect=_find_tap_case_a), mock.patch.object(
                        agent, "capture_state", side_effect=_cap_case_a
                    ), mock.patch.object(
                        agent, "find_all_matches", return_value=[]
                    ), mock.patch.object(
                        agent, "tap_point", side_effect=_tap_case_a
                    ), mock.patch.object(
                        agent, "_evaluate_upgrade_tap", side_effect=_eval_case_a
                    ), mock.patch.object(
                        agent, "swipe_down_list"
                    ), mock.patch.object(
                        agent, "swipe_up_list"
                    ), mock.patch.object(
                        bot, "capture_learned_knowledge_async"
                    ), mock.patch.object(
                        bot, "capture_event_photo_async"
                    ):
                        agent.check_buildings(frame)

                    # Strictly top-to-bottom below Castle: Line 2 (405) -> Line 3 (605) -> Line 4 (805)
                    self.assertGreaterEqual(len(tapped_targets), 3)
                    self.assertEqual(tapped_targets[:3], [(1700, 405), (1700, 605), (1700, 805)])
                    reloaded_a = brain_lock.load_brain()
                    self.assertNotIn("Castle", reloaded_a["active_timers"])
                    self.assertNotIn("Wishing Fountain", reloaded_a["building_scores"])
                    self.assertEqual(reloaded_a["stats"]["upgrades_started"], 4 if (1700, 200) in tapped_targets else 3)

                # Case B: Only 1 builder free -> upgrades Line 2 (Wishing Fountain), second tap opens Busy Builder modal & stops cleanly with 1 assignment and zero penalty
                tmp_brain_b = os.path.join(tmpdir, "agent_brain_b.json")
                tmp_lock_b = os.path.join(tmpdir, "agent_brain_b.json.lock")
                with mock.patch.object(brain_lock, "BRAIN_FILE", tmp_brain_b), mock.patch.object(
                    brain_lock, "DEFAULT_BRAIN_FILE", tmp_default
                ), mock.patch.object(brain_lock, "LOCK_FILE", tmp_lock_b), mock.patch("time.sleep"):
                    agent_b = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
                    agent_b.screen_w = w
                    agent_b.screen_h = h
                    agent_b.debug = False
                    agent_b.use_vision = False
                    agent_b.template_cache = {}
                    agent_b.brain = brain_lock.load_brain()
                    before_sawmill_score = agent_b.brain["building_scores"]["Sawmill"]

                    state_b: set[str] = set()
                    taps_b: list[tuple[int, int]] = []
                    modal_ocr = [("All Builders Busy", "All Builders Busy", 960, 460), ("Speed Up", "Speed Up", 960, 620)]

                    def _cap_b():
                        return frame, _make_page0(state_b)

                    def _tap_b(tx, ty):
                        taps_b.append((tx, ty))
                        if len(taps_b) == 1:
                            state_b.add("row2")
                        return True

                    eval_count_b = {"n": 0}
                    def _eval_b(*_a):
                        eval_count_b["n"] += 1
                        if eval_count_b["n"] == 1:
                            return "verified", frame, _make_page0(state_b)
                        return "busy_or_resources", frame, modal_ocr

                    with mock.patch.object(
                        agent_b, "find_and_tap", side_effect=lambda _s, t: "builder_menu" in t or "close_btn" in t
                    ), mock.patch.object(
                        agent_b, "capture_state", side_effect=_cap_b
                    ), mock.patch.object(
                        agent_b, "find_all_matches", return_value=[]
                    ), mock.patch.object(
                        agent_b, "tap_point", side_effect=_tap_b
                    ), mock.patch.object(
                        agent_b, "_evaluate_upgrade_tap", side_effect=_eval_b
                    ), mock.patch.object(
                        agent_b, "swipe_down_list"
                    ), mock.patch.object(
                        bot, "capture_learned_knowledge_async"
                    ), mock.patch.object(
                        bot, "capture_event_photo_async"
                    ):
                        agent_b.check_buildings(frame)

                    self.assertEqual(taps_b, [(1700, 405), (1700, 605)])
                    reloaded_b = brain_lock.load_brain()
                    self.assertEqual(reloaded_b["stats"]["upgrades_started"], 1)
                    self.assertEqual(reloaded_b["building_scores"]["Sawmill"], before_sawmill_score)

                # Case C: Lower buildings checked/cooldown across pages -> swipes back up and upgrades Castle last
                tmp_brain_c = os.path.join(tmpdir, "agent_brain_c.json")
                tmp_lock_c = os.path.join(tmpdir, "agent_brain_c.json.lock")
                with mock.patch.object(brain_lock, "BRAIN_FILE", tmp_brain_c), mock.patch.object(
                    brain_lock, "DEFAULT_BRAIN_FILE", tmp_default
                ), mock.patch.object(brain_lock, "LOCK_FILE", tmp_lock_c), mock.patch("time.sleep"):
                    # Put Sawmill on cooldown so Page 0 only has Castle eligible alongside Sawmill; Page 1 has Farm eligible
                    brain_lock.save_brain(cooldowns_update={"Sawmill": time.time() + 1800})
                    agent_c = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
                    agent_c.screen_w = w
                    agent_c.screen_h = h
                    agent_c.debug = False
                    agent_c.use_vision = False
                    agent_c.template_cache = {}
                    agent_c.brain = brain_lock.load_brain()

                    page_state_c = {"page": 0, "farm_done": False, "castle_done": False}
                    tapped_order_c: list[int] = []

                    def _ocr_c():
                        if page_state_c["page"] == 0:
                            ocr = [
                                ("Castle", "Castle", 350, 180),
                                ("Time needed: 14:27:47", "Time needed: 14:27:47", 450, 240),
                                ("Lumber Mill", "Lumber Mill", 350, 420),
                                ("Time needed: 00:20:40", "Time needed: 00:20:40", 450, 480),
                                ("Upgrade", "Upgrade", 1700, 440),
                            ]
                            if page_state_c["castle_done"]:
                                ocr.append(("", "14:27:47", 950, 240))
                                ocr.append(("Speed Up", "Speed Up", 1700, 200))
                            else:
                                ocr.append(("Upgrade", "Upgrade", 1700, 200))
                            return ocr
                        ocr1 = [("Farm", "Farm", 350, 300)]
                        if page_state_c["farm_done"]:
                            ocr1.append(("", "00:10:00", 950, 360))
                            ocr1.append(("Free", "Free", 1700, 320))
                        else:
                            ocr1.append(("Time needed: 00:10:00", "Time needed: 00:10:00", 450, 360))
                            ocr1.append(("Upgrade", "Upgrade", 1700, 320))
                        return ocr1

                    def _swipe_dn_c():
                        page_state_c["page"] = min(1, page_state_c["page"] + 1)

                    def _swipe_up_c():
                        page_state_c["page"] = max(0, page_state_c["page"] - 1)

                    def _tap_c(_tx, ty):
                        tapped_order_c.append(ty)
                        if page_state_c["page"] == 1:
                            page_state_c["farm_done"] = True
                        elif abs(ty - 200) <= 40:
                            page_state_c["castle_done"] = True
                        return True

                    with mock.patch.object(
                        agent_c, "find_and_tap", side_effect=lambda _s, t: "builder_menu" in t
                    ), mock.patch.object(
                        agent_c, "capture_state", side_effect=lambda: (frame, _ocr_c())
                    ), mock.patch.object(
                        agent_c, "find_all_matches", return_value=[]
                    ), mock.patch.object(
                        agent_c, "tap_point", side_effect=_tap_c
                    ), mock.patch.object(
                        agent_c, "_evaluate_upgrade_tap", side_effect=lambda *_a: ("verified", frame, _ocr_c())
                    ), mock.patch.object(
                        agent_c, "swipe_down_list", side_effect=_swipe_dn_c
                    ) as m_dn, mock.patch.object(
                        agent_c, "swipe_up_list", side_effect=_swipe_up_c
                    ) as m_up, mock.patch.object(
                        bot, "capture_learned_knowledge_async"
                    ), mock.patch.object(
                        bot, "capture_event_photo_async"
                    ):
                        agent_c.check_buildings(frame)

                    # Page 1 Farm (y=320) upgraded FIRST, then swiped back up to Page 0 Castle (y=200) LAST!
                    self.assertEqual(tapped_order_c, [320, 200])
                    m_dn.assert_called()
                    m_up.assert_called()
                    reloaded_c = brain_lock.load_brain()
                    self.assertEqual(reloaded_c["stats"]["upgrades_started"], 2)

    def test_castle_upgrade_never_uses_gems(self):
        extra_mods = self._runtime_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import bot
            import brain_lock
            import reliability as rel

            w, h = 1920, 1080
            bg = (48, 56, 68)
            gold_bgr = (85, 205, 248)  # Yellow/Gold 'Upgrade Now' gem button color
            blue_bgr = (242, 196, 134)  # Standard Blue 'Upgrade' button color

            frame = [[bg for _ in range(w)] for _ in range(h)]
            # Paint yellow 'Upgrade Now' box at (1411, 200) and blue 'Upgrade' box at (1700, 200)
            for yy in range(175, 225):
                for xx in range(1340, 1485):
                    frame[yy][xx] = gold_bgr
                for xx in range(1640, 1765):
                    frame[yy][xx] = blue_bgr

            agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
            agent.screen_w = w
            agent.screen_h = h
            agent.debug = False
            agent.use_vision = False
            agent.template_cache = {}
            agent.device = mock.MagicMock()
            agent.safety_guard = rel.SafetyGuard(hourly_action_cap=0, delay_enabled=False)

            castle_ocr = [
                ("Castle", "Castle", 350, 180),
                ("Time needed: 14:27:47", "Time needed: 14:27:47", 450, 240),
                ("Upgrade Now", "Upgrade Now", 1411, 190),
                ("1455", "1,455", 1425, 216),
                ("Upgrade", "Upgrade", 1700, 200),
            ]

            # 1. Yellow 'Upgrade Now' gem button is ALWAYS rejected (even if template matcher matched it)
            self.assertTrue(agent._is_gold_gem_button_region(frame, 1411, 200, castle_ocr))
            self.assertFalse(agent._is_gold_gem_button_region(frame, 1700, 200, castle_ocr))

            with mock.patch.object(agent, "find_all_matches", return_value=[(1411, 200)]):
                btns = agent.find_building_upgrade_buttons(frame, castle_ocr)
            self.assertEqual(btns, [(1700, 200)])

            # 2. SafetyGuard blocks 'Upgrade Now' tap (1411, 200) while allowing Castle's blue 'Upgrade' tap (1700, 200)
            ok_gem, reason_gem = agent.safety_guard.check_tap_safe(castle_ocr, x=1411, y=200, screen_w=w, screen_h=h)
            self.assertFalse(ok_gem)
            self.assertIn("gem", reason_gem)

            ok_blue, _ = agent.safety_guard.check_tap_safe(castle_ocr, x=1700, y=200, screen_w=w, screen_h=h)
            self.assertTrue(ok_blue)

            # 3. tap_text_ocr(..., ["Upgrade"]) skips 'Upgrade Now' and taps only plain 'Upgrade'
            agent._last_ocr_items = list(castle_ocr)
            with mock.patch.object(bot, "check_human_takeover"), mock.patch.object(bot, "record_bot_tap"):
                tapped_upgrade = agent.tap_text_ocr(castle_ocr, ["Upgrade"])
            self.assertTrue(tapped_upgrade)
            cmd = agent.device.shell.call_args[0][0]
            tx = int(cmd.split()[2])
            self.assertGreaterEqual(tx, 1680)

            # 4. Insufficient resource / Replenish with Gems / Upgrade Now confirm dialog NEVER taps Confirm
            agent.device.shell.reset_mock()
            replenish_modal = [
                ("Insufficient Resources", "Insufficient Resources", 960, 420),
                ("Replenish with 120 Gems?", "Replenish with 120 Gems?", 960, 500),
                ("Confirm", "Confirm", 960, 640),
            ]
            agent._last_ocr_items = replenish_modal
            with mock.patch.object(bot, "check_human_takeover"), mock.patch.object(agent, "find_and_tap", return_value=False):
                agent.clear_popups(frame, replenish_modal)
                self.assertFalse(agent.tap_point(960, 640, bypass_cap=True))
            agent.device.shell.assert_not_called()

            # 5. _attempt_building_upgrade refuses any gold button candidate without tapping or penalizing Castle
            with tempfile.TemporaryDirectory() as tmpdir:
                tmp_brain = os.path.join(tmpdir, "agent_brain.json")
                tmp_default = os.path.join(tmpdir, "agent_brain.default.json")
                tmp_lock = os.path.join(tmpdir, "agent_brain.json.lock")
                import shutil
                shutil.copyfile(os.path.join(app.BASE_DIR, "agent_brain.default.json"), tmp_default)
                with mock.patch.object(brain_lock, "BRAIN_FILE", tmp_brain), mock.patch.object(
                    brain_lock, "DEFAULT_BRAIN_FILE", tmp_default
                ), mock.patch.object(brain_lock, "LOCK_FILE", tmp_lock):
                    agent.brain = brain_lock.load_brain()
                    castle_before = agent.brain["building_scores"]["Castle"]
                    with mock.patch.object(agent, "tap_point") as m_tap:
                        outcome, *_ = agent._attempt_building_upgrade(
                            screen=frame,
                            ocr_items=castle_ocr,
                            upgrade_buttons=[(1411, 200)],
                            b_name="Castle",
                            score=castle_before,
                            base_score=castle_before,
                            ux=1411,
                            uy=200,
                            page=0,
                            boosted_this_cycle=set(),
                            detected_timers={},
                            observed_idle_buildings=set(),
                            upgrades_this_cycle=0,
                            shortest_timer=None,
                        )
                    self.assertEqual(outcome, "gem_blocked")
                    m_tap.assert_not_called()
                    self.assertEqual(brain_lock.load_brain()["building_scores"]["Castle"], castle_before)

    def test_bot_button_no_flicker_when_external_bot_pid_running_and_stale_pid_cleanup(self):
        import brain_lock

        class _FakeBtn:
            def __init__(self, text="▶  Start Bot"):
                self.text = text
                self.palette = None
                self.state = "normal"

            def configure(self, **kw):
                if "text" in kw:
                    self.text = kw["text"]
                if "state" in kw:
                    self.state = kw["state"]

            def cget(self, key):
                return self.text if key == "text" else self.state

            def set_palette(self, bg, hover_bg, press_bg, border_color):
                self.palette = (bg, hover_bg, press_bg, border_color)

        class _FakeBadge:
            def __init__(self):
                self.config = {}

            def configure(self, **kw):
                self.config.update(kw)

        with tempfile.TemporaryDirectory() as tmpdir:
            bot_pid_file = os.path.join(tmpdir, "bot.pid")
            with open(bot_pid_file, "w", encoding="utf-8") as fh:
                fh.write("888888")

            dash = app.IKAgentDashboard.__new__(app.IKAgentDashboard)
            dash._closing = False
            dash._starting_bot = False
            dash._bot_wanted_running = True
            dash._auto_restart_pending = False
            dash._bot_start_gen = 0
            dash._poll_tick = 1
            dash._env_ready = False
            dash._bot_pid_file = bot_pid_file
            dash._check_external_learner_pid = False
            dash._current_debug_log_path = os.path.join(tmpdir, "debug.log")
            dash.log_pos = 0
            dash.teach_log_pos = 0
            dash.bot_proc = None
            dash.teach_proc = None
            dash.btn_start_bot = _FakeBtn()
            dash.btn_learner = _FakeBtn("👁  Start Learner")
            dash.status_badge = _FakeBadge()
            dash.logs = []
            dash.append_log = lambda msg, source="bot": dash.logs.append(msg)
            dash._has_active_cooldowns = lambda: False
            dash._safe_after = lambda _ms, _fn: None
            dash._record_stop_diary_summary = lambda _lbl: None

            dup_proc = mock.MagicMock()
            dup_proc.poll.return_value = 0
            dup_proc.returncode = 0
            dash.bot_proc = dup_proc

            with mock.patch.object(app, "_pid_is_alive", return_value=True), mock.patch.object(
                app, "_resolve_debug_log_path", create=True
            ), mock.patch.object(dash, "_resolve_debug_log_path", return_value=dash._current_debug_log_path), mock.patch.object(
                dash, "_tail_log_file"
            ), mock.patch("subprocess.Popen") as m_popen:
                dash._poll_status_and_logs()
                # Must stay on Stop Bot / FARMING ACTIVE and NEVER log code-0 watchdog loop or spawn duplicate
                self.assertEqual(dash.btn_start_bot.text, "■  Stop Bot")
                self.assertEqual(dash.status_badge.config.get("text"), "FARMING ACTIVE")
                self.assertFalse(dash._auto_restart_pending)
                self.assertFalse(any("exited unexpectedly" in ln for ln in dash.logs))

                dash.start_bot()
                dash._watchdog_restart_bot()
                m_popen.assert_not_called()
                self.assertEqual(dash.btn_start_bot.text, "■  Stop Bot")

                # Clicking Stop Bot stops the attached external bot PID cleanly
                with mock.patch.object(app, "terminate_bot_pid", return_value=True) as m_term:
                    dash.toggle_bot()
                    m_term.assert_called_once_with(888888, bot_pid_file)
                self.assertEqual(dash.btn_start_bot.text, "▶  Start Bot")
                self.assertEqual(dash.status_badge.config.get("text"), "OFFLINE")

            # Verify enforce_single_instance reclaims bot.pid if Windows recycled the PID onto an unrelated process
            with open(bot_pid_file, "w", encoding="utf-8") as fh:
                fh.write("777777")
            fake_proc = mock.MagicMock()
            fake_proc.status.return_value = "running"
            fake_proc.cmdline.return_value = [r"C:\Windows\System32\notepad.exe"]
            fake_psutil = mock.MagicMock()
            fake_psutil.STATUS_ZOMBIE = "zombie"
            fake_psutil.pid_exists.return_value = True
            fake_psutil.Process.return_value = fake_proc
            with mock.patch.object(brain_lock, "psutil", fake_psutil):
                brain_lock.enforce_single_instance(bot_pid_file)
            with open(bot_pid_file, "r", encoding="utf-8") as fh:
                self.assertEqual(fh.read().strip(), str(os.getpid()))
            brain_lock.release_single_instance(bot_pid_file)
            self.assertFalse(os.path.exists(bot_pid_file))

    def test_start_bot_never_auto_starts_on_launch_and_tight_pid_matching(self):
        import brain_lock

        class _FakeBtn:
            def __init__(self, text="▶  Start Bot"):
                self.text = text
                self.palette = None
                self.state = "normal"

            def configure(self, **kw):
                if "text" in kw:
                    self.text = kw["text"]
                if "state" in kw:
                    self.state = kw["state"]

            def cget(self, key):
                return self.text if key == "text" else self.state

            def set_palette(self, bg, hover_bg, press_bg, border_color):
                self.palette = (bg, hover_bg, press_bg, border_color)

        class _FakeBadge:
            def __init__(self):
                self.config = {"text": "READY"}

            def configure(self, **kw):
                self.config.update(kw)

        with tempfile.TemporaryDirectory() as tmpdir:
            bot_pid_file = os.path.join(tmpdir, "bot.pid")
            with open(bot_pid_file, "w", encoding="utf-8") as fh:
                fh.write("991122")

            # 1. GUI/unrelated cmdline ('IK-Agent.exe' without --worker-bot, or empty/AccessDenied) NEVER matches bot.pid
            fake_gui_proc = mock.MagicMock()
            fake_gui_proc.status.return_value = "running"
            fake_gui_proc.cmdline.return_value = [r"C:\IK-Agent\IK-Agent.exe"]

            fake_psutil = mock.MagicMock()
            fake_psutil.STATUS_ZOMBIE = "zombie"
            fake_psutil.pid_exists.return_value = True
            fake_psutil.Process.return_value = fake_gui_proc

            with mock.patch.dict(sys.modules, {"psutil": fake_psutil}), mock.patch.object(
                brain_lock, "psutil", fake_psutil
            ):
                self.assertIsNone(app.get_running_bot_pid(bot_pid_file))
                self.assertFalse(brain_lock._pid_matches_script(991122, bot_pid_file))

                # AccessDenied also returns None / False
                class AccessDenied(Exception):
                    pass

                fake_psutil.Process.side_effect = AccessDenied("denied")
                self.assertIsNone(app.get_running_bot_pid(bot_pid_file))
                self.assertFalse(brain_lock._pid_matches_script(991122, bot_pid_file))

                # Real bot.py / --worker-bot DOES match
                fake_psutil.Process.side_effect = None
                fake_bot_proc = mock.MagicMock()
                fake_bot_proc.status.return_value = "running"
                fake_bot_proc.cmdline.return_value = [r"C:\IK-Agent\IK-Agent.exe", "--worker-bot"]
                fake_psutil.Process.return_value = fake_bot_proc
                self.assertEqual(app.get_running_bot_pid(bot_pid_file), 991122)
                self.assertTrue(brain_lock._pid_matches_script(991122, bot_pid_file))

            # 2. Dashboard with _bot_wanted_running = False (opening software) NEVER flips button to Stop Bot
            dash = app.IKAgentDashboard.__new__(app.IKAgentDashboard)
            dash._closing = False
            dash._starting_bot = False
            dash._bot_wanted_running = False
            dash._auto_restart_pending = False
            dash._bot_start_gen = 0
            dash._poll_tick = 1
            dash._env_ready = False
            dash._bot_pid_file = bot_pid_file
            dash._check_external_learner_pid = False
            dash._current_debug_log_path = os.path.join(tmpdir, "debug.log")
            dash.log_pos = 0
            dash.teach_log_pos = 0
            dash.bot_proc = None
            dash.teach_proc = None
            dash.btn_start_bot = _FakeBtn()
            dash.btn_learner = _FakeBtn("👁  Start Learner")
            dash.status_badge = _FakeBadge()
            dash.append_log = lambda *_a, **_kw: None
            dash._has_active_cooldowns = lambda: False
            dash._safe_after = lambda _ms, _fn: None

            with mock.patch.object(app, "get_running_bot_pid", return_value=991122), mock.patch.object(
                dash, "_resolve_debug_log_path", return_value=dash._current_debug_log_path
            ), mock.patch.object(dash, "_tail_log_file"):
                self.assertFalse(dash._is_bot_running())
                dash._poll_status_and_logs()
                self.assertEqual(dash.btn_start_bot.text, "▶  Start Bot")
                self.assertNotEqual(dash.status_badge.config.get("text"), "FARMING ACTIVE")
                self.assertFalse(dash._bot_wanted_running)

    def test_ollama_60s_page_watchdog_and_mission_gifts_stall_fixes(self):
        with mock.patch.dict(sys.modules, self._runtime_stubs()):
            import bot
            import reliability as rel

            class _Frame:
                def __init__(self, tag):
                    self.tag = tag
                    self.shape = (1080, 1920, 3)

            mission_frame = _Frame("mission")
            city_frame = _Frame("city")
            mission_ocr = [
                ("Mission", "Mission", 280, 42),
                ("Alliance Missions", "Alliance Missions", 95, 780),
                ("Level 3 Alliance Gift", "Level 3 Alliance Gift", 460, 185),
            ]
            city_ocr = [("Castle", "Castle", 960, 500)]

            agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
            agent.screen_w = 1920
            agent.screen_h = 1080
            agent.debug = False
            agent.use_vision = True
            agent.template_cache = {}
            agent.device = mock.MagicMock()
            agent.safety_guard = rel.SafetyGuard(hourly_action_cap=0, delay_enabled=False)
            agent._last_ocr_items = list(mission_ocr)
            agent._last_task_progress_at = 100.0
            agent._page_entered_at = 100.0
            agent._active_page_sig = "missions:mission"

            # 1. Before 60s elapsed -> healthy, Ollama NOT queried
            with mock.patch.object(agent, "ask_ollama_vision") as m_vis:
                self.assertTrue(
                    agent.verify_page_progress_or_return_home(
                        mission_frame, mission_ocr, step_name="missions", now=145.0
                    )
                )
                m_vis.assert_not_called()

            # 2. At >= 60s with Ollama verifying task_performing=True -> continues cleanly & resets timer
            with mock.patch.object(
                agent,
                "ask_ollama_vision",
                return_value={"screen_state": "Combat", "action": "none", "button_text": None, "task_performing": True},
            ) as m_vis, mock.patch.object(agent, "is_on_city_screen", return_value=False):
                self.assertTrue(
                    agent.verify_page_progress_or_return_home(
                        mission_frame, mission_ocr, step_name="combat", now=165.0
                    )
                )
                m_vis.assert_called_once()
                self.assertEqual(agent._last_task_progress_at, 165.0)

            # 3. At >= 60s with no task performing -> returns game to City home screen via back_arrow.png
            agent._last_task_progress_at = 100.0
            taps = []
            state_seq = [
                (mission_frame, mission_ocr),
                (mission_frame, mission_ocr),
                (city_frame, city_ocr),
                (city_frame, city_ocr),
            ]

            def _fake_cap():
                return state_seq.pop(0) if state_seq else (city_frame, city_ocr)

            def _fake_find_tap(scr, tpl, *_a, **_kw):
                taps.append(tpl)
                # Simulate close_btn_blue false match NOT working, back_arrow working!
                return tpl == "templates/back_arrow.png"

            with mock.patch.object(
                agent,
                "ask_ollama_vision",
                return_value={"screen_state": "Alliance Missions", "action": "none", "button_text": None, "task_performing": False},
            ), mock.patch.object(agent, "capture_state", side_effect=_fake_cap), mock.patch.object(
                agent, "find_and_tap", side_effect=_fake_find_tap
            ), mock.patch.object(
                agent, "is_on_city_screen", side_effect=lambda s, _o=None: getattr(s, "tag", "") == "city"
            ), mock.patch("time.sleep"):
                res = agent.verify_page_progress_or_return_home(
                    mission_frame, mission_ocr, step_name="missions", now=170.0
                )
                self.assertFalse(res)
                self.assertIn("templates/back_arrow.png", taps)
                self.assertEqual(agent._active_page_sig, "home")

            # 4. claim_alliance_gifts ignores 'Rileybg ... Activity Chest' chest row & stops instead of hammering 'Claim All' 5x
            gifts_ocr = [
                ("Activity", "Activity", 409, 384),
                ("Golden", "Golden", 410, 724),
                ("Rileybg presentsyoua Rare Alliance Activity Chest", "Rileybg presentsyoua Rare Alliance Activity Chest", 1067, 236),
                ("Claim All", "Claim All", 1456, 880),
            ]
            ocr_tap_calls = []

            def _record_ocr_tap(items, words, region_key=None, **_kw):
                ocr_tap_calls.append((list(words), region_key, [it[1] for it in items]))
                # Only succeed when Claim All is requested explicitly, or left tab Golden is clicked
                if "Claim All" in words:
                    return True
                if "Golden" in words and region_key == "left_sidebar_tabs":
                    return True
                return False

            with mock.patch.object(
                agent, "capture_state", return_value=(mission_frame, gifts_ocr)
            ), mock.patch.object(
                agent,
                "find_and_tap",
                side_effect=lambda _s, tpl, *_a, **_kw: tpl in ("templates/alliance_gifts_icon.png", "templates/back_arrow.png"),
            ), mock.patch.object(
                agent, "tap_text_ocr", side_effect=_record_ocr_tap
            ), mock.patch.object(
                agent, "tap", return_value=True
            ), mock.patch.object(
                agent, "verify_page_progress_or_return_home", return_value=True
            ), mock.patch.object(
                agent, "is_on_city_screen", return_value=True
            ), mock.patch("time.sleep"):
                claimed = agent.claim_alliance_gifts(city_frame, [])
                # Claimed All once per tab (Activity + Golden = 2), zero individual-loop repeats!
                self.assertEqual(claimed, 2)
                claim_all_count = sum(1 for words, _, _ in ocr_tap_calls if words == ["Claim All"])
                self.assertEqual(claim_all_count, 2)
                # Tab selection used left_sidebar_tabs so 'Rileybg ... Activity Chest' at x=1067 could never be tapped
                tab_calls = [rk for words, rk, _ in ocr_tap_calls if "Activity" in words or "Golden" in words]
                self.assertTrue(all(rk == "left_sidebar_tabs" for rk in tab_calls))

    def test_freeze_home_log_filter_and_60s_human_pause_countdown(self):
        import collections as _col

        # 1. Pure filter isolates 1-min freeze detections & automatic home recovery events only
        sample_lines = [
            "2026-12-17 01:47:48 [INFO] --- 1. Checking City Claims ---",
            "2026-12-17 01:48:00 [ADB] already connected to 127.0.0.1:5555",
            "2026-12-17 01:49:10 [WARNING] [OLLAMA WATCHDOG] No active task performing on 'missions:alliance' for 60s — returning to City home screen.",
            "2026-12-17 01:49:12 [INFO] [RECOVERY] Returned to City home screen cleanly via templates/back_arrow.png.",
            "2026-12-17 01:50:00 [WARNING] [FREEZE RECOVERY] Restarting com.gtarcade.ioe.global (frozen_same_screen)...",
            "2026-12-17 01:51:00 [WARNING] [PAUSED] You are playing - bot stepped aside.",
            "2026-12-17 01:51:00 [INFO] [PAUSED TIMER] Bot start in 60s (resets on your tap).",
        ]
        entries = [(ln, app.classify_log_line(ln)) for ln in sample_lines]
        self.assertEqual(app.classify_log_line(sample_lines[-1]), "warning")
        isolated = app.filter_log_lines(entries, "recovery")
        self.assertEqual(len(isolated), 3)
        self.assertTrue(all("[OLLAMA WATCHDOG]" in txt or "[RECOVERY]" in txt or "[FREEZE RECOVERY]" in txt for txt, _ in isolated))

        # 2. preview.html contains exact synchronized Freeze/Home filter tab & PAUSED TIMER in-place upserting
        preview_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "preview.html")
        with open(preview_path, "r", encoding="utf-8") as fh:
            preview_html = fh.read()
        self.assertIn('data-level="recovery"', preview_html)
        self.assertIn(">Freeze/Home<", preview_html)
        self.assertIn("isFreezeOrRecoveryLog", preview_html)
        self.assertIn("PAUSED_TIMER_REGEX", preview_html)

        # 3. app.IKAgentDashboard.append_log updates [PAUSED TIMER] in-place cleanly and finalizes on [RESUME]
        inserted_batches = []
        dash = app.IKAgentDashboard.__new__(app.IKAgentDashboard)
        dash._closing = False
        dash._log_data_dir = None
        dash._active_log_source = "all"
        dash._active_log_level = "all"
        dash._log_buffers = {
            "all": _col.deque(maxlen=100),
            "bot": _col.deque(maxlen=100),
            "learner": _col.deque(maxlen=100),
        }
        dash._inline_log_texts = {}
        dash._human_pause_active = False
        dash._human_pause_secs = 0
        dash._human_pause_updated_mono = 0.0
        dash._human_pause_source = "bot"
        dash._human_pause_tick_pending = False
        dash._insert_log_entries = lambda items: inserted_batches.extend(items)
        dash._set_adb_button_connected = lambda _connected: None

        dash.append_log("2026-12-17 01:51:00 [PAUSED] You are playing - bot stepped aside.", source="bot")
        dash.append_log("2026-12-17 01:51:00 [INFO] [PAUSED TIMER] Bot start in 58s (resets on your tap).", source="bot")
        dash.append_log("2026-12-17 01:51:05 [INFO] [PAUSED TIMER] Bot start in 53s (resets on your tap).", source="bot")
        dash.append_log("2026-12-17 01:51:07 [INFO] [PAUSED TIMER] Bot start in 60s (resets on your tap).", source="bot")

        timer_lines_in_buf = [txt for txt, _ in dash._log_buffers["all"] if "[PAUSED TIMER]" in txt]
        self.assertEqual(len(timer_lines_in_buf), 1)
        self.assertIn("Bot start in 60s (resets on your tap).", timer_lines_in_buf[0])
        self.assertTrue(dash._human_pause_active)
        self.assertEqual(dash._human_pause_secs, 60)

        # Simulated 1s tick decreases 60s -> 57s when Learner activity file is absent (fallback)
        dash._human_pause_updated_mono = time.monotonic() - 3.1
        dash._tick_human_pause_countdown()
        self.assertEqual(dash._human_pause_secs, 57)
        timer_lines_after_tick = [txt for txt, _ in dash._log_buffers["all"] if "[PAUSED TIMER]" in txt]
        self.assertEqual(len(timer_lines_after_tick), 1)
        self.assertIn("Bot start in 57s (resets on your tap).", timer_lines_after_tick[0])

        dash.append_log("2026-12-17 01:52:07 [RESUME] You stopped playing - bot is playing again.", source="bot")
        self.assertFalse(dash._human_pause_active)
        self.assertEqual(dash._human_pause_secs, 0)
        timer_lines_resumed = [txt for txt, _ in dash._log_buffers["all"] if "[PAUSED TIMER]" in txt]
        self.assertEqual(len(timer_lines_resumed), 1)
        self.assertIn("Bot start in 0s (resumed).", timer_lines_resumed[0])

        # 4. bot.get_human_pause_remaining_seconds & bot.run() follow the exact 60s rules + reset on tap
        with mock.patch.dict(sys.modules, self._runtime_stubs()):
            import bot

            with tempfile.TemporaryDirectory() as tmpdir:
                ha_path = os.path.join(tmpdir, "human_activity.json")
                with open(ha_path, "w", encoding="utf-8") as fh:
                    json.dump({"heartbeat_ts": 1000.0, "last_human_tap_ts": 985.0}, fh)
                paused, rem, reason = bot.get_human_pause_remaining_seconds(now=1000.0, data_dir=tmpdir)
                self.assertTrue(paused)
                self.assertEqual(reason, "human_tap")
                self.assertAlmostEqual(rem, 45.0, places=2)

                # New user tap resets remaining time back toward 60s
                with open(ha_path, "w", encoding="utf-8") as fh:
                    json.dump({"heartbeat_ts": 1005.0, "last_human_tap_ts": 1004.5}, fh)
                paused2, rem2, _ = bot.get_human_pause_remaining_seconds(now=1005.0, data_dir=tmpdir)
                self.assertTrue(paused2)
                self.assertAlmostEqual(rem2, 59.5, places=2)

                # Past 60s -> no longer paused
                paused3, rem3, _ = bot.get_human_pause_remaining_seconds(now=1066.0, data_dir=tmpdir)
                self.assertFalse(paused3)
                self.assertEqual(rem3, 0.0)

            # bot.run() emits reducing [PAUSED TIMER] lines alongside [PAUSED] while sleeping 5s
            agent = bot.IKAutomationAgent.__new__(bot.IKAutomationAgent)
            agent.use_vision = False
            agent.debug = False
            agent._current_diary_date = "2026-12-17"
            agent._session_recoveries = 0
            agent._last_bot_action_ts = None
            agent._sync_reliability_settings = lambda: {}
            agent.is_ollama_planner_enabled = lambda: False
            agent.ensure_game_foreground = lambda: False

            class _StopLoop(BaseException):
                pass

            pause_seq = [(True, 58.0, "human_tap"), (True, 58.0, "human_tap"), (True, 53.0, "human_tap"), (True, 53.0, "human_tap")]

            def _seq_pause(**_kw):
                return pause_seq.pop(0) if pause_seq else (False, 0.0, "human_idle")

            sleep_calls = []

            def _fake_sleep(sec):
                sleep_calls.append(sec)
                if len(sleep_calls) >= 2:
                    raise _StopLoop()

            logged_infos = []
            with mock.patch.object(bot, "load_brain", return_value={}), mock.patch.object(
                bot, "get_human_pause_remaining_seconds", side_effect=_seq_pause
            ), mock.patch.object(
                bot, "reflect_daily", return_value=None
            ), mock.patch.object(
                bot.logger, "info", side_effect=lambda m, *_a, **_kw: logged_infos.append(str(m))
            ), mock.patch("time.sleep", side_effect=_fake_sleep):
                with self.assertRaises(_StopLoop):
                    agent.run()

            self.assertEqual(sleep_calls, [5, 5])
            self.assertEqual(sum(1 for m in logged_infos if "[PAUSED] You are playing" in m), 1)
            timer_msgs = [m for m in logged_infos if "[PAUSED TIMER]" in m]
            self.assertEqual(timer_msgs, [
                "[PAUSED TIMER] Bot start in 58s (resets on your tap).",
                "[PAUSED TIMER] Bot start in 53s (resets on your tap).",
            ])


if __name__ == "__main__":
    unittest.main()






