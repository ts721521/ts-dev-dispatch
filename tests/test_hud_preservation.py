"""HUD preservation regressions: extracted definitions, entirely synthetic boundaries."""
import ast
import io
import json
import re
import threading
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if ROOT.name == "tests":
    ROOT = ROOT.parent
SCRIPTS = ROOT / "mb-dispatch/scripts"
if not SCRIPTS.is_dir():
    SCRIPTS = ROOT / "platforms/codex/dev-dispatch/source/pkg/mb-dispatch/scripts"
GROUPS = ("exec_prod", "exec_tool", "review", "review_live", "queue", "blocked", "unlabeled", "merged")


def definitions(filename, names, methods=()):
    tree = ast.parse((SCRIPTS / filename).read_text(encoding="utf-8"))
    nodes = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.name in names]
    if methods:
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Hud")
        nodes.append(ast.ClassDef(name="View", bases=[], keywords=[], decorator_list=[],
                                 body=[n for n in cls.body if isinstance(n, ast.FunctionDef)
                                       and n.name in methods]))
    env = {"json": json, "re": re, "Path": Path, "threading": threading,
           "time": types.SimpleNamespace(time=lambda: 10000, strftime=lambda *a: "12:00"),
           "GROUPS": GROUPS, "RUN_DONE_EXACT": ("merged",), "RUN_DONE_PREFIX": ("aborted",),
           "LOST_GRACE_MIN": 25, "PAGE_LIMIT": 50, "PAGE_SAFE": 10, "API": "http://fixture.invalid",
           "T3_REPORT_HEAD": "### T3", "DELIVERED_RE": re.compile(r"^## receipt"),
           "DECISION_PREFIX": "decision", "FT_AUX": "aux", "FT_SECT": "sect",
           "FT_BODY": "body", "FT_MONO": "mono", "SP1": 4, "SP2": 8, "SP3": 12,
           "DONE_SEAT_CAP": 20, "C_MUTED": "gray", "C_TEXT": "text", "C_AMBER": "amber",
           "C_BLUE": "blue", "C_GREEN": "green", "C_RED": "red", "C_BG": "bg",
           "C_BORDER": "border", "SP4": 16, "EMPTY_TXT": {"workers": "No workers"},
           "dur_txt": lambda *a: "1m", "model_short": lambda x: x,
           "parse_ts": lambda x: 1, "pool_short": lambda x: x,
           "is_decision_pending": lambda x: False, "domain_of": lambda x: "tool"}
    module = ast.fix_missing_locations(ast.Module(body=nodes, type_ignores=[]))
    exec(compile(module, "<synthetic HUD definitions>", "exec"), env)
    return env


class NoDisk:
    def __truediv__(self, other):
        return self

    def exists(self):
        return False


class HudPreservationTests(unittest.TestCase):
    def process_env(self, result=None, error=None):
        env = definitions("huddata.py", ("pid_alive", "refresh_alive_batch"))
        def run(*a, **kw):
            if error:
                raise error
            return result
        env.update(_ALIVE_CACHE={}, subprocess=types.SimpleNamespace(run=run))
        return env

    def test_process_success_dead_unknown_and_cache(self):
        valid = types.SimpleNamespace(returncode=0, stdout='"python.exe","123","Console","1","1 K"\n')
        for result, expected in ((valid, True),
                                 (types.SimpleNamespace(returncode=1, stdout=""), None),
                                 (types.SimpleNamespace(returncode=0, stdout="bad csv"), None),
                                 (types.SimpleNamespace(returncode=0, stdout=""), None)):
            with self.subTest(result=result):
                env = self.process_env(result)
                env["_ALIVE_CACHE"]["123"] = (True, 0)
                env["refresh_alive_batch"]([123])
                self.assertIs(env["pid_alive"](123), expected)
        env = self.process_env(valid)
        self.assertIs(env["pid_alive"](999), False)
        env = self.process_env(error=OSError("synthetic"))
        self.assertIsNone(env["pid_alive"](123))
        for pid in (None, True, -1, "bad", "²", "9" * 5000):
            self.assertIsNone(env["pid_alive"](pid))

    def store_env(self, states):
        env = definitions("huddata.py", ("Store", "review_badge", "review_seat_active"))
        runs = {"1": {"pid": 1, "status": "running", "branch": "t1", "startedAt": "T"},
                "2-review": {"pid": 2, "status": "running", "kind": "t3-review", "startedAt": "T"}}
        env.update(load_runs=lambda: runs, refresh_alive_batch=lambda *a: None,
                   pid_alive=lambda pid: states[pid], _exit_ep=lambda *a: 1, WORKERS=NoDisk(),
                   quota_state=types.SimpleNamespace(canon=lambda x: x),
                   quota_usage=types.SimpleNamespace(source_abbr=lambda x: "SRC", source_full=lambda x: "Source"))
        store = env["Store"]()
        store._board = {"1": {"state": "S-执行中", "title": "worker"},
                        "2": {"state": "S-审查", "title": "review"}}
        return env, store

    def test_unknown_store_never_derives_dead_or_live_review(self):
        env, store = self.store_env({1: None, 2: None})
        store.poll_workers()
        snap = store.snapshot()
        self.assertEqual(snap["counts"]["workers_unknown"], 2)
        self.assertEqual(snap["counts"]["workers_alive"], 0)
        for row in snap["workers"]:
            self.assertIsNone(row["alive"])
            self.assertTrue(row["probe_unknown"])
            self.assertFalse(row["lost"] or row["grace"])
        self.assertFalse(snap["tickets"]["exec_tool"][0]["lost"])
        badge = snap["tickets"]["review"][0]["badge"]
        self.assertIn("未核实", badge)
        self.assertFalse(snap["tickets"]["review_live"])
        self.assertEqual(snap["review_stat"]["running"], 0)
        self.assertIsNone(env["review_badge"]("2", {}, {"status": "running", "pid": 2}, False)[1])
        for state in (True, False):
            _, known = self.store_env({1: state, 2: state})
            known.poll_workers()
            self.assertEqual(known.snapshot()["counts"]["workers_unknown"], 0)
            self.assertEqual(known.snapshot()["counts"]["workers_alive"], 2 if state else 0)

    def pagination(self, pages, comments=False):
        env = definitions("huddata.py", ("_issue_pages", "gitea_issues", "issue_comment_facts"))
        calls = []
        class Request:
            def __init__(self, url):
                self.url = url
            def add_header(self, *a):
                pass
        def open_page(req, **kw):
            page = int(req.url.rsplit("page=", 1)[1])
            calls.append(page)
            row = pages[page - 1] if page <= len(pages) else []
            if isinstance(row, Exception):
                raise row
            return io.BytesIO(json.dumps(row).encode())
        env.update(_auth=lambda: "synthetic", urllib=types.SimpleNamespace(
            request=types.SimpleNamespace(Request=Request, urlopen=open_page)))
        result = env["issue_comment_facts"]("1") if comments else env["gitea_issues"]()
        return result, calls, env

    @staticmethod
    def issues(count):
        return [{"number": i + 1, "title": "fixture", "state": "open", "labels": []} for i in range(count)]

    def test_explicit_empty_tail_short_pages_and_bounds(self):
        for count, size in ((49, 50), (50, 50), (500, 50), (7, 3)):
            rows = self.issues(count)
            pages = [rows[i:i + size] for i in range(0, count, size)]
            (board, ok), calls, _ = self.pagination(pages)
            self.assertTrue(ok)
            self.assertEqual(len(board), count)
            self.assertEqual(len(calls), len(pages) + 1)
        rows = self.issues(501)
        (board, ok), calls, _ = self.pagination([rows[i:i + 50] for i in range(0, 501, 50)])
        self.assertFalse(ok)
        self.assertFalse(board)
        self.assertEqual(calls[-1], 11)

    def test_invalid_or_failed_pages_preserve_board(self):
        row = self.issues(1)
        for pages in ([row, row], [row, OSError("fixture")], [{"bad": "shape"}],
                      [[{"number": 1}]], [[{"number": True}]]):
            result, _, _ = self.pagination(pages)
            self.assertEqual(result, ({}, False))
        env, store = self.store_env({1: None, 2: None})
        before = dict(store._board)
        env.update(gitea_issues=lambda: ({}, False), load_quota_state=lambda: {},
                   heartbeat_snapshot=lambda: {}, dispatch_mode=types.SimpleNamespace(hud_snap=lambda: {}))
        store.poll_board()
        self.assertEqual(store._board, before)
        self.assertFalse(store.snapshot()["board_ok"])

    def test_comment_stream_requires_unique_ids_and_real_tail(self):
        rows = [{"id": i + 1, "body": "old"} for i in range(500)]
        rows[-1]["body"] = "## receipt"
        self.assertEqual(self.pagination([rows[i:i + 50] for i in range(0, 500, 50)], True)[0], (False, True))
        pages = [rows[i:i + 50] for i in range(0, 500, 50)] + [[{"id": 501, "body": "rework"}]]
        self.assertEqual(self.pagination(pages, True)[0], (False, False))
        for pages in ([[{"id": 1, "body": "## receipt"}], [{"id": 1, "body": "old"}]],
                      [[{"body": "## receipt"}]], [[{"id": 1, "body": None}]]):
            self.assertEqual(self.pagination(pages, True)[0], (False, False))

    def test_empty_logs_and_new_file_recover_incrementally(self):
        env = definitions("huddata.py", ("scan_usage_log",))
        files, opens = [], []
        clock = [1000]
        class Log:
            name = "day.log"
            body = "first\n"
            def __lt__(self, other):
                return self.name < other.name
            def open(self, **kw):
                opens.append(self.name)
                return io.StringIO(self.body)
        env.update(quota_state=types.SimpleNamespace(CODEX_BACKEND=False), USAGE_TTL=300,
                   USAGE_MAX_FILES=2, _USAGE_CACHE={"files": None, "data": {}, "done": set(), "offset": 0, "ts": 0},
                   time=types.SimpleNamespace(time=lambda: clock[0]), V2_LOGS=types.SimpleNamespace(glob=lambda p: files),
                   _absorb_balance=lambda line, data: data.update({line.strip(): True}))
        self.assertEqual(env["scan_usage_log"](), {})
        self.assertEqual(env["_USAGE_CACHE"]["files"], ())
        log = Log()
        files.append(log)
        clock[0] += 301
        self.assertEqual(env["scan_usage_log"](), {"first": True})
        log.body += "second\n"
        clock[0] += 301
        self.assertEqual(env["scan_usage_log"](), {"first": True, "second": True})
        self.assertEqual(len(opens), 2)
        older = Log()
        older.name, older.body = "aaa.log", "older\n"
        files.append(older)
        clock[0] += 301
        self.assertEqual(env["scan_usage_log"](), {"older": True, "first": True, "second": True})
        clock[0] += 301
        env["scan_usage_log"]()
        self.assertEqual(opens.count("aaa.log"), 1)
        env["quota_state"].CODEX_BACKEND = True
        env["V2_LOGS"].glob = lambda *a: self.fail("Codex must not scan logs")
        if "CODEX_BACKEND" in env["scan_usage_log"].__code__.co_names:
            self.assertEqual(env["scan_usage_log"](), {})


    def test_follow_timer_survives_free_dock_and_errors(self):
        env = definitions("hud.py", ("host_follow_action",), ("_follow_host",))
        view = env["View"]()
        events = []
        view.root = types.SimpleNamespace(after=lambda *a: events.append("after"),
                                          withdraw=lambda: events.append("hide"), deiconify=lambda: events.append("show"))
        view._apply_geom = lambda: None
        view.host_hidden = False
        for docked, hide in ((False, False), (True, True), (True, False), (False, False), (True, True)):
            view.docked, view.host_want_hide = docked, hide
            before = events.count("after")
            view._follow_host()
            self.assertEqual(events.count("after"), before + 1)
        self.assertIn("hide", events)
        self.assertIn("show", events)
        view.host_hidden = False
        view.root.withdraw = lambda: (_ for _ in ()).throw(RuntimeError("fixture"))
        before = events.count("after")
        view._follow_host()
        self.assertEqual(events.count("after"), before + 1)

    def test_usage_unsupported_replaces_old_numbers_and_renders_na(self):
        _, store = self.store_env({1: False, 2: False})
        env = store.poll_usage.__globals__
        store._usage = {"ok": True, "today": {"total": 123}}
        env["quota_usage"].build_summary = lambda **kw: {
            "unsupported": True, "ok": True, "today": {"total": 0}, "notes": ["Codex unsupported"]}
        store.poll_usage()
        result = store.snapshot()["usage"]
        self.assertTrue(result["unsupported"])
        self.assertFalse(result["ok"])
        self.assertEqual(result["today"]["total"], 0)
        ui = definitions("hud.py", (), ("_render_usage",))
        view = ui["View"]()
        view._snap, view.W = {"usage": result}, 300
        drawn = []
        view._t = lambda x, y, text, **kw: drawn.append(text)
        view._fit = lambda text, *a: text
        view._render_usage(0)
        self.assertIn("Usage N/A — unsupported", drawn)
        self.assertFalse(any("0 tok" in text or "Today" in text for text in drawn))

    def test_unknown_render_and_hash_are_visible_and_distinct(self):
        _, store = self.store_env({1: None, 2: None})
        store.poll_workers()
        snap = store.snapshot()
        ui = definitions("hud.py", (), ("_exec_state", "_card_tip", "_card_exec", "_row_ticket_exec", "_row_worker", "_sync_str", "_hash_vm", "render_top"))
        ui['quota_state'] = types.SimpleNamespace(ALL_POOLS=[])
        ui['hb_alert'] = lambda snap: False
        view = ui["View"]()
        view._snap, view.W = snap, 340
        view.tab = view.TAB_BOARD = 'board'
        view.TAB_PLAN, view.TAB_QUOTA = 'plan', 'quota'
        view.mode, view.top_expanded, view.docked = 'side', False, True
        view.done_all = view.done_open = False
        view.usage_day = 'today'
        view._want_w = lambda: 340
        drawn, pulses = [], []
        view._t = lambda x, y, text, **kw: drawn.append(str(text)) or 1
        view._fm = lambda *a: types.SimpleNamespace(measure=len)
        view._wrap_title = lambda title, *a: [title]
        view._fit = view._fit_e = lambda text, *a: text
        view._w = lambda x: 5
        view._short = lambda text, limit: text[:limit]
        for name in ('_hover_row', '_tip_bind', '_icons', '_bind_row', '_live_dur'):
            setattr(view, name, lambda *a, **kw: None)
        view._pulse_dot = lambda x, y, kind, tag: pulses.append(kind)
        view._tier_txt = lambda x: str(x)
        view._dur_str = lambda x: '1m'
        view._exit_live = {}
        ticket = snap['tickets']['exec_tool'][0]
        self.assertEqual(view._exec_state(ticket), 'unknown')
        view._card_exec(0, ticket)
        view._row_ticket_exec(0, ticket, 40)
        view._row_worker(0, snap['workers'][0])
        self.assertTrue(any('活性未核实' in text for text in drawn))
        self.assertFalse(any('失联' in text or '退席' in text or '审中' in text for text in drawn))
        self.assertNotIn('alive', pulses)
        self.assertIn('未核实', view._sync_str())
        before = view._hash_vm(snap)
        ticket['probe_unknown'] = False
        self.assertNotEqual(view._hash_vm(snap), before)
        ticket['probe_unknown'] = True
        snap['usage'] = {'ok': False, 'today': {'total': 0}}
        before = view._hash_vm(snap)
        snap['usage']['unsupported'] = True
        self.assertNotEqual(view._hash_vm(snap), before)
        view.TAB_DONE, view.TAB_USAGE = 'done', 'usage'
        view.BAR_H = 56
        view.cv = types.SimpleNamespace(tag_bind=lambda *a: None, create_line=lambda *a, **kw: None,
                                        configure=lambda **kw: None)
        view._rr = view._buttons = lambda *a, **kw: None
        view._any_depleted = lambda: False
        view.render_top()
        self.assertIn('工人活性未核实', drawn)
        self.assertNotIn('No workers', drawn)
        snap['board_ok'] = False
        self.assertIn('活性未核实', view._sync_str())


if __name__ == '__main__':
    unittest.main()
