import ast
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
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

    def configure(self, **kwargs):
        self.config.update(kwargs)

    config_widget = configure

    def cget(self, key):
        return self.config.get(key)

    def pack(self, **_kwargs):
        return self

    def pack_propagate(self, _flag):
        pass

    def pack_forget(self):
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
    fake_ttk = types.SimpleNamespace(
        Style=_FakeStyle,
        PanedWindow=_FakeWidget,
        Treeview=_FakeTreeview,
        Scrollbar=_FakeWidget,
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
        try:
            import psutil  # noqa: F401
        except ImportError:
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
        try:
            import psutil  # noqa: F401
        except ImportError:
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
        self.assertEqual(app.classify_log_line("[LEARNED BUILDING] 'Wall' -> 9.0"), "success")
        self.assertEqual(app.classify_log_line("[ADB] Connecting..."), "system")

        entries = [
            ("line1", "info"),
            ("line2", "warning"),
            ("line3", "error"),
            ("line4", "success"),
        ]
        self.assertEqual(len(app.filter_log_lines(entries, "all")), 4)
        self.assertEqual(len(app.filter_log_lines(entries, "info")), 2)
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
                            ndarray=object,
                            uint8=int,
                            frombuffer=lambda buf, dtype=None: buf,
                        )
                    elif mod_name == "cv2":
                        extra_mods[mod_name] = types.SimpleNamespace(
                            IMREAD_COLOR=1,
                            imdecode=lambda buf, flag=1: buf,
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
                with mock.patch.object(brain_lock, "BRAIN_FILE", tmp_brain), mock.patch.object(
                    brain_lock, "DEFAULT_BRAIN_FILE", tmp_default
                ), mock.patch.object(brain_lock, "LOCK_FILE", tmp_lock), mock.patch.object(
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
        try:
            import psutil  # noqa: F401
        except ImportError:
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


    def test_knowledge_capture_crop_store_and_github_sync(self):
        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import knowledge_capture as kc
            import numpy as _np

            frame = _np.zeros((1080, 1920, 3), dtype=_np.uint8)
            frame[340:460, 1400:1620] = (40, 180, 90)

            with tempfile.TemporaryDirectory() as tmpdir:
                kdir = os.path.join(tmpdir, "knowledge_base")
                cdir = os.path.join(kdir, "crops")
                fdir = os.path.join(kdir, "frames")
                idx_file = os.path.join(kdir, "knowledge_index.json")
                with mock.patch.object(kc, "KNOWLEDGE_DIR", kdir), mock.patch.object(
                    kc, "CROPS_DIR", cdir
                ), mock.patch.object(kc, "FRAMES_DIR", fdir), mock.patch.object(
                    kc, "INDEX_FILE", idx_file
                ):
                    # 1. Capture crop using Ollama Vision crop suggestion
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
                    self.assertTrue(os.path.exists(os.path.join(kdir, entry["crop_file"])))
                    self.assertTrue(os.path.exists(os.path.join(kdir, entry["frame_file"])))
                    self.assertTrue(os.path.exists(os.path.join(kdir, entry["meta_file"])))
                    self.assertEqual(kc.get_knowledge_stats(), {"total": 1, "synced": 0, "unsynced": 1})

                    # 2. Rapid duplicate (same label+note within 60s) is deduplicated
                    entry_dup = kc.capture_learned_knowledge(
                        frame,
                        label="Castle",
                        kind="building",
                        note="Upgrade verified (+1.5)",
                        use_vision=False,
                    )
                    self.assertEqual(entry_dup["id"], entry["id"])
                    self.assertEqual(kc.get_knowledge_stats()["total"], 1)

                    # 3. GitHub sync uploads crop + frame + metadata and marks synced_to_github=True
                    api_calls = []

                    def _fake_api(url, token, method="GET", payload=None, timeout=15.0):
                        api_calls.append((method, url))
                        if method == "GET" and url.endswith("/git/ref/heads/knowledge"):
                            return {"object": {"sha": "abc123"}}
                        if method == "GET" and "?ref=knowledge" in url:
                            import io
                            raise kc.urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO(b""))
                        return {"content": {"path": url}}

                    with mock.patch.object(kc, "_github_api_request", side_effect=_fake_api):
                        res = kc.sync_knowledge_to_github(
                            repo="Noor-Junior45/InfinityKingdom_agents",
                            branch="knowledge",
                            token="ghp_testtoken123",
                        )
                    self.assertTrue(res["ok"], res)
                    self.assertEqual(res["uploaded"], 1)
                    self.assertEqual(kc.get_knowledge_stats(), {"total": 1, "synced": 1, "unsynced": 0})
                    put_urls = [u for m, u in api_calls if m == "PUT"]
                    self.assertEqual(len(put_urls), 3)

        self.assertEqual(app.classify_log_line("[KNOWLEDGE] Saved crop castle.png"), "success")


    def test_test_agent_audits_and_live_probe(self):
        extra_mods = self._missing_runtime_module_stubs()
        with mock.patch.dict(sys.modules, extra_mods):
            import test_agent as ta
            import numpy as _np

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

        # 0. Verify equal Start/Stop button widths, non-overlapping sliding toggle, and centered medium window
        self.assertEqual(dash.btn_start_bot._width, dash.btn_stop_bot._width)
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

        # 3. Verify Bot start/stop & Learner start/stop launch exact commands
        fake_bot_proc = mock.MagicMock()
        fake_bot_proc.pid = 4321
        fake_bot_proc.poll.return_value = None

        with mock.patch("subprocess.Popen", return_value=fake_bot_proc) as mock_popen:
            dash.start_bot()
            time.sleep(0.1)
            self.assertIs(dash.bot_proc, fake_bot_proc)
            cmd = mock_popen.call_args[0][0]
            self.assertIn(app.BOT_SCRIPT, cmd)
            self.assertIn("--vision-model", cmd)
            self.assertIn("moondream", cmd)

            dash.stop_bot()
            fake_bot_proc.terminate.assert_called_once()
            self.assertIsNone(dash.bot_proc)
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

        # 4. Verify Reset Brain red trash icon & invokes brain_lock.reset_brain() via subprocess
        self.assertEqual(dash.btn_reset_brain._icon, "trash")
        self.assertEqual(dash.btn_reset_brain._icon_color, "#EF4444")
        with mock.patch("subprocess.run") as mock_run:
            dash.reset_brain_clicked()
            time.sleep(0.1)
            reset_cmd = mock_run.call_args[0][0]
            self.assertEqual(reset_cmd[2], "from brain_lock import reset_brain; reset_brain()")

        # 4b. Verify Connect BlueStacks ADB updates button text to Connected on success, keeps equal width with ADB Port box, and resets when port edits
        self.assertEqual(dash.btn_connect_adb.cget("text"), "Connect BlueStacks ADB")
        expected_right_w = dash._adb_port_box.cget("width")
        self.assertEqual(dash.btn_connect_adb._width, expected_right_w)
        dash.connect_adb_clicked()
        time.sleep(0.1)
        self.assertEqual(dash.btn_connect_adb.cget("text"), "✓  ADB Connected")
        self.assertEqual(dash.btn_connect_adb._width, expected_right_w)
        dash.adb_port_var.set("5565")
        self.assertEqual(dash.btn_connect_adb.cget("text"), "Connect BlueStacks ADB")
        self.assertEqual(dash.btn_connect_adb._width, expected_right_w)

        # 5. Verify Log filtering, source switching, and truncation recovery
        dash.append_log("2026-12-13 06:00:00 [ERROR] Sample error", source="bot")
        dash._switch_log_level("error")
        self.assertIn("Sample error", dash.log_box.content)
        dash._switch_log_source("learner")
        dash.append_log("2026-12-13 06:01:00 [LEARNED BUILDING] 'Wall' -> Priority: 9.5", source="learner")
        dash._switch_log_level("all")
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

        # 7. Verify Setup & Diagnostics modal opens cleanly
        with mock.patch.object(app, "check_ollama_status", return_value=(True, "Ollama online · 'moondream' installed")):
            dash.open_setup_modal()
            self.assertIsNotNone(dash._setup_win)

        # 8. Clean shutdown persists preferences safely
        with tempfile.TemporaryDirectory() as tmpdir:
            with mock.patch.object(app, "LAUNCHER_CONFIG", os.path.join(tmpdir, "launcher_config.json")):
                dash.on_close()
        self.assertTrue(root.destroyed)


if __name__ == "__main__":
    unittest.main()
