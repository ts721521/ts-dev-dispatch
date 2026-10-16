"""#74–77 isolated original-function regressions; no configured runtime imports."""

import ast
import contextlib
import io
import json
import os
import re
import stat
import subprocess
import tempfile
import time
import types
import unittest
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from unittest import mock

SCRIPTS = (
    Path(__file__).resolve().parents[1]
    / "platforms/codex/dev-dispatch/source/pkg/mb-dispatch/scripts"
)


def definitions(filename, **values):
    tree = ast.parse((SCRIPTS / filename).read_text(encoding="utf-8"))
    nodes = [
        node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.ClassDef))
    ]
    future = ast.ImportFrom(
        module="__future__", names=[ast.alias(name="annotations")], level=0
    )
    env = {
        "Path": Path,
        "contextmanager": contextlib.contextmanager,
        "json": json,
        "os": os,
        "re": re,
        "stat": stat,
        "subprocess": subprocess,
        "time": time,
        "urllib": urllib,
        "uuid": uuid,
        "OBSERVE_DELAY_S": 90,
        "TEMPLATE": Path("synthetic-template"),
    }
    env.update(values)
    exec(
        compile(
            ast.fix_missing_locations(
                ast.Module(body=[future, *nodes], type_ignores=[])
            ),
            "<isolated original definitions>",
            "exec",
        ),
        env,
    )
    env.update(values)
    return env


class ConfigurationBoundaryTests(unittest.TestCase):
    def test_suffix_explicit_and_auto_are_not_positional(self):
        for args in (
            ["123", "--suffix", "b"],
            ["--suffix", "b", "123"],
            ["--auto", "--suffix", "b"],
        ):
            env = definitions(
                "new_meta_review.py",
                sys=types.SimpleNamespace(argv=["tool", *args, "--dry-run"]),
                SUFFIX_RE=re.compile("[a-z0-9]{0,3}"),
                predict_next=lambda: 123,
                issue_title=lambda date, suffix: "title" + suffix,
                load_template=lambda: ("header", "body"),
                render_body=lambda *args: "rendered",
            )
            with self.subTest(args=args), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(env["main"](), 0)

    def test_suffix_invalid_or_missing_is_rejected(self):
        for args in (["123", "--suffix"], ["123", "--suffix", "UPPER"]):
            env = definitions(
                "new_meta_review.py",
                sys=types.SimpleNamespace(argv=["tool", *args, "--dry-run"]),
                SUFFIX_RE=re.compile("[a-z0-9]{0,3}"),
            )
            with self.subTest(args=args), self.assertRaises(SystemExit):
                env["main"]()

    def test_unknown_balance_retains_prior_state_and_schedule(self):
        class Response:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def read(self):
                return b"{}"

        for prior in ("depleted", "unknown"):
            for kind in ("unreachable", "http_503", "rate_limited", "quota_limit"):
                entry = {"state": prior, "consec_429": 3, "recover_probe_due": "keep"}
                env = definitions(
                    "quota_state.py",
                    PROBE_UA="synthetic",
                    UNSTABLE_STATE="unstable",
                    canon=lambda p: p,
                    _ssl_context=lambda: ("fake", None),
                    _ts=lambda *args: "now",
                    load_state=lambda: {"pool": entry},
                    save_state=lambda state: None,
                    entry=lambda state, pool: state[pool],
                    _quota_limit=lambda *args, **kw: {"kind": kind},
                )
                with mock.patch.object(
                    urllib.request, "urlopen", return_value=Response()
                ):
                    verdict = env["probe_pool"](
                        "pool", "fake", "https://bigmodel.invalid"
                    )
                self.assertEqual(verdict, "balance_unknown")
                self.assertEqual(entry["state"], prior)
                self.assertEqual(entry["recover_probe_due"], "keep")
                self.assertEqual(entry["consec_429"], 3)

    def test_codex_public_usage_entries_do_not_read_any_external_state(self):
        quota = types.SimpleNamespace(CODEX_BACKEND=True, V2_CONFIG_PATH="never-read")
        env = definitions(
            "quota_usage.py",
            quota_state=quota,
            ROLE_ORDER=("worker", "review", "dispatcher", "other"),
            SOURCE_ABBR={},
            SOURCE_ORDER=(),
            ROLE_LABEL={},
            _CONFIG_NAMES_CACHE=None,
            _SOURCE_FULL_FALLBACK={"bigmodel": "Bigmodel - API Key"},
        )

        def forbidden(*args, **kwargs):
            raise AssertionError("unexpected external state read")

        with (
            mock.patch.object(Path, "stat", forbidden),
            mock.patch.object(Path, "read_text", forbidden),
        ):
            self.assertEqual(env["_config_names"](), {})
            self.assertEqual(env["source_full"]("bigmodel"), "Bigmodel - API Key")
            self.assertTrue(env["build_ledger"]()["unsupported"])
            summary = env["build_summary"]()
            self.assertTrue(summary["unsupported"])
            self.assertFalse(summary["ok"])
            self.assertTrue(env["selftest"]()[0])

    def test_valid_balance_and_explicit_no_plan_keep_existing_classification(self):
        class Response:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def read(self):
                return b"{}"

        for balance, expected in (
            ({"kind": "quota_limit", "tokens_pct": 0}, "ok"),
            ({"kind": "quota_limit", "tokens_pct": 100}, "depleted"),
            ({"kind": "no_plan"}, "ok"),
            ({"kind": "auth_failed"}, "auth_failed"),
        ):
            env = definitions(
                "quota_state.py",
                canon=lambda p: p,
                PROBE_UA="fixture",
                _ssl_context=lambda: ("fake", None),
                _quota_limit=lambda *a, **k: balance,
                record_probe=lambda *a: None,
            )
            with mock.patch.object(urllib.request, "urlopen", return_value=Response()):
                self.assertEqual(
                    env["probe_pool"]("pool", "fake", "https://bigmodel.invalid"),
                    expected,
                )

    def test_non_codex_usage_still_uses_explicit_fixture_database(self):
        class Unavailable(Exception):
            pass

        calls = []

        def connect(database, **kwargs):
            calls.append(database)
            raise Unavailable()

        env = definitions(
            "quota_usage.py",
            quota_state=types.SimpleNamespace(),
            sqlite3=types.SimpleNamespace(connect=connect, Error=Unavailable),
            ROLE_ORDER=("worker", "review", "dispatcher", "other"),
        )
        with tempfile.TemporaryDirectory(prefix="usage-fixture-") as td:
            root = Path(td)
            ledger = env["build_ledger"](
                db_path=root / "fixture.sqlite",
                workers=root,
                runs_path=root / "runs.json",
            )
        self.assertEqual(len(calls), 1)
        self.assertIn("fixture.sqlite?mode=ro", calls[0])
        self.assertNotIn("unsupported", ledger)


class CorpusPreservationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="corpus-preserve-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        isolated = mock.patch.dict(
            os.environ, {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        )
        isolated.start()
        self.addCleanup(isolated.stop)
        self.source = self.root / "source"
        self.source.mkdir()
        self.g(self.source, "init", "-q", "-b", "main")
        self.g(self.source, "config", "user.name", "fixture")
        self.g(self.source, "config", "user.email", "fixture@local.invalid")
        (self.source / "knowledge.toml").write_bytes(b'[meta]\nname="fixture"\n')
        self.g(self.source, "add", ".")
        self.g(self.source, "commit", "-qm", "base")
        self.clone = self.root / "clone"
        self.env = definitions(
            "corpus_auto_merge.py",
            CORPUS_CLONE=self.source,
            TEMP_CLONE=self.clone,
            GIT_TIMEOUT=15,
            _TOKEN_RE=re.compile("impossible-token"),
            log=lambda *args: None,
            _KNOWN_EXT={".md", ".toml"},
            _CAT_ENTRY_RE=re.compile(r"^\s*-\s*\[[^\]]+\]\(([^)\s]+)\)"),
            PRECHECK_DEL_FILES_FLOOR=50,
            PRECHECK_DEL_FILES_PCT=0.01,
            PRECHECK_DEL_LINES_MAX=100000,
        )
        self.env["ensure_clone"](str(self.source), self.clone)

    def g(self, path, *args):
        return subprocess.check_output(
            ["git", "-C", str(path), *args],
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            timeout=20,
        ).strip()

    def test_new_owned_clone_and_integrated_advanced_head_reuse(self):
        self.assertTrue((self.clone / ".git/corpus-auto-merge-owner.json").is_file())
        (self.source / "next.md").write_bytes(b"new\n")
        self.g(self.source, "add", ".")
        self.g(self.source, "commit", "-qm", "next")
        self.env["ensure_clone"](str(self.source), self.clone)
        self.assertEqual(
            self.g(self.clone, "rev-parse", "HEAD"),
            self.g(self.source, "rev-parse", "HEAD"),
        )
        # created_head remains the original baseline and does not freeze current HEAD.
        self.env["ensure_clone"](str(self.source), self.clone)
        self.assertNotEqual(
            json.loads((self.clone / ".git/corpus-auto-merge-owner.json").read_text())[
                "created_head"
            ],
            self.g(self.clone, "rev-parse", "HEAD"),
        )
        self.env["_cleanup_temp"]()
        self.assertTrue(self.clone.exists())

    def test_old_unowned_and_partial_directories_are_retained(self):
        for name, repository in (("unowned", True), ("partial", False)):
            target = self.root / name
            target.mkdir()
            if repository:
                self.g(target, "init", "-q")
            marker = target / "human.txt"
            marker.write_bytes(b"keep")
            with self.assertRaises(self.env["FailClosed"]):
                self.env["ensure_clone"](str(self.source), target)
            self.assertEqual(marker.read_bytes(), b"keep")
            self.assertFalse((target / ".git/corpus-auto-merge-owner.json").exists())

    def test_dirty_untracked_ignored_and_git_activity_remain_unchanged(self):
        tracked = self.clone / "knowledge.toml"
        original = tracked.read_bytes()
        tracked.write_bytes(b"human edit")
        with self.assertRaises(self.env["FailClosed"]):
            self.env["ensure_clone"](str(self.source), self.clone)
        self.assertEqual(tracked.read_bytes(), b"human edit")
        tracked.write_bytes(original)
        marker = self.clone / "human-notes.txt"
        marker.write_bytes(b"keep")
        with self.assertRaises(self.env["FailClosed"]):
            self.env["ensure_clone"](str(self.source), self.clone)
        self.assertEqual(marker.read_bytes(), b"keep")
        marker.unlink()
        (self.clone / ".git/info/exclude").write_text("ignored.txt\n")
        marker = self.clone / "ignored.txt"
        marker.write_bytes(b"ignored keep")
        with self.assertRaises(self.env["FailClosed"]):
            self.env["ensure_clone"](str(self.source), self.clone)
        self.assertEqual(marker.read_bytes(), b"ignored keep")
        marker.unlink()
        marker = self.clone / ".git/index.lock"
        marker.write_bytes(b"active")
        with self.assertRaises(self.env["FailClosed"]):
            self.env["ensure_clone"](str(self.source), self.clone)
        self.assertEqual(marker.read_bytes(), b"active")

    def test_current_root_and_nested_are_retained_sibling_is_allowed(self):
        before = Path.cwd()
        (self.clone / "nested").mkdir()
        try:
            for cwd in (self.clone, self.clone / "nested"):
                os.chdir(cwd)
                with self.assertRaises(self.env["FailClosed"]):
                    self.env["ensure_clone"](str(self.source), self.clone)
            sibling = self.root / "clone-sibling"
            sibling.mkdir()
            os.chdir(sibling)
            self.env["ensure_clone"](str(self.source), self.clone)
        finally:
            os.chdir(before)

    def test_unintegrated_head_and_remote_owner_mismatch_are_retained(self):
        (self.clone / "local.md").write_bytes(b"unpublished\n")
        self.g(self.clone, "add", ".")
        self.g(self.clone, "commit", "-qm", "unpublished")
        tip = self.g(self.clone, "rev-parse", "HEAD")
        with self.assertRaises(self.env["FailClosed"]):
            self.env["ensure_clone"](str(self.source), self.clone)
        self.assertEqual(self.g(self.clone, "rev-parse", "HEAD"), tip)
        with self.assertRaises(self.env["FailClosed"]):
            self.env["ensure_clone"](str(self.root / "other"), self.clone)

    def test_active_tool_lock_refuses_second_instance(self):
        with self.env["_owned_clone"](self.clone, str(self.source)):
            with self.assertRaises(self.env["FailClosed"]):
                with self.env["_owned_clone"](self.clone, str(self.source)):
                    self.fail("active clone admitted")

    def test_owner_mismatch_and_fetch_failure_do_not_mutate_tree(self):
        owner_path = self.clone / ".git/corpus-auto-merge-owner.json"
        owner = owner_path.read_bytes()
        changed = json.loads(owner)
        changed["token"] = "invalid"
        owner_path.write_text(json.dumps(changed))
        with self.assertRaises(self.env["FailClosed"]):
            self.env["ensure_clone"](str(self.source), self.clone)
        owner_path.write_bytes(owner)
        actual = self.env["git"]
        tip = self.g(self.clone, "rev-parse", "HEAD")

        def fail_fetch(clone, *args, **kw):
            if args[0] == "fetch":
                raise RuntimeError("synthetic fetch failure")
            return actual(clone, *args, **kw)

        self.env["git"] = fail_fetch
        with self.assertRaises(RuntimeError):
            self.env["ensure_clone"](str(self.source), self.clone)
        self.assertEqual(self.g(self.clone, "rev-parse", "HEAD"), tip)
        self.assertEqual(owner_path.read_bytes(), owner)

    def test_reparse_parent_is_rejected_before_clone_mutation(self):
        original = Path.lstat
        linked = types.SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400)
        with mock.patch.object(
            Path,
            "lstat",
            autospec=True,
            side_effect=lambda p: linked if p == self.clone else original(p),
        ):
            with self.assertRaises(self.env["FailClosed"]):
                self.env["ensure_clone"](str(self.source), self.clone)

    def test_merge_start_and_abort_require_this_runs_unchanged_baseline(self):
        marker = self.clone / ".git/MERGE_HEAD"
        baseline = self.g(self.clone, "rev-parse", "HEAD")
        self.g(self.source, "checkout", "-qb", "sync/residual")
        (self.source / "new.md").write_bytes(b"new\n")
        self.g(self.source, "add", ".")
        self.g(self.source, "commit", "-qm", "new")
        self.g(self.clone, "fetch", "origin")
        marker.write_text(baseline + "\n")
        with self.assertRaises(self.env["FailClosed"]):
            self.env["merge_all"](self.clone, ["sync/residual"])
        self.assertEqual(marker.read_text().strip(), baseline)
        actual = self.env["git"]
        trace = []
        for drift in ("head", "marker"):

            def changed(clone, *args, **kwargs):
                trace.append(args)
                if args == ("rev-parse", "--verify", "HEAD") and drift == "head":
                    return types.SimpleNamespace(stdout="f" * 40)
                if (
                    args == ("rev-parse", "--verify", "MERGE_HEAD")
                    and drift == "marker"
                ):
                    return types.SimpleNamespace(stdout="e" * 40)
                return actual(clone, *args, **kwargs)

            self.env["git"] = changed
            with self.subTest(drift=drift), self.assertRaises(self.env["FailClosed"]):
                self.env["_abort_owned_merge"](self.clone, baseline, baseline)
            self.assertEqual(marker.read_text().strip(), baseline)
        self.assertNotIn(("merge", "--abort"), trace)

    def test_no_marker_already_up_to_date_result_never_aborts(self):
        actual = self.env["git"]
        trace = []

        def race_to_ancestor(clone, *args, **kwargs):
            trace.append(args)
            if args[:2] == ("merge-base", "--is-ancestor"):
                return types.SimpleNamespace(stdout="", returncode=1)
            return actual(clone, *args, **kwargs)

        self.env["git"] = race_to_ancestor
        baseline = self.g(self.clone, "rev-parse", "HEAD")
        lines, count = self.env["merge_all"](self.clone, ["main"])
        self.assertEqual(count, 0)
        self.assertEqual(self.g(self.clone, "rev-parse", "HEAD"), baseline)
        self.assertNotIn(("merge", "--abort"), trace)
        self.assertTrue(any("no MERGE_HEAD" in line for line in lines))

    def test_conflict_resolution_checks_ownership_before_every_write(self):
        baseline = "b" * 40
        expected = "e" * 40
        marker = self.clone / ".git/MERGE_HEAD"
        for scenario in (
            "foreign",
            "head-drift",
            "missing",
            "unknown",
            "changes-between",
            "owned",
        ):
            trace = []
            resolved = []
            marker.write_text(expected + "\n")
            self.env["_merge_baseline"] = lambda clone: baseline
            self.env["precheck_branch"] = lambda *args: (True, "synthetic")

            def fake_git(clone, *args, **kwargs):
                trace.append(args)
                if args[:2] == ("merge-base", "--is-ancestor"):
                    return types.SimpleNamespace(returncode=1, stdout="")
                if args == ("rev-parse", "--verify", "HEAD"):
                    return types.SimpleNamespace(
                        stdout="f" * 40 if scenario == "head-drift" else baseline
                    )
                if args == ("rev-parse", "--verify", "origin/sync/synthetic^{commit}"):
                    return types.SimpleNamespace(stdout=expected)
                if args[:1] == ("merge",) and "--no-commit" in args:
                    if scenario == "missing":
                        marker.unlink()
                    return types.SimpleNamespace(
                        returncode=1, stdout="", stderr="synthetic conflict"
                    )
                if args == ("diff", "--name-only", "--diff-filter=U"):
                    return types.SimpleNamespace(
                        stdout="" if len(resolved) == 2 else "a.md\nb.md\n"
                    )
                if args == ("rev-parse", "--verify", "MERGE_HEAD"):
                    if scenario == "unknown":
                        raise RuntimeError("synthetic marker query failure")
                    foreign = scenario == "foreign" or (
                        scenario == "changes-between" and bool(resolved)
                    )
                    return types.SimpleNamespace(
                        stdout="a" * 40 if foreign else expected
                    )
                if args == ("commit", "--no-edit"):
                    return types.SimpleNamespace(returncode=0, stdout="")
                if args == ("merge", "--abort"):
                    self.fail("uncertain/foreign conflict must never be aborted")
                self.fail("unexpected synthetic Git call: " + repr(args))

            self.env["git"] = fake_git
            self.env["resolve_conflict"] = lambda clone, path, branch: (
                resolved.append(path) or "synthetic resolution"
            )
            self.env["index_check"] = lambda *args: []
            self.env["dedup_catalog"] = lambda *args: []
            with self.subTest(scenario=scenario):
                if scenario == "owned":
                    _, count = self.env["merge_all"](self.clone, ["sync/synthetic"])
                    self.assertEqual(count, 1)
                    self.assertEqual(resolved, ["a.md", "b.md"])
                    self.assertIn(("commit", "--no-edit"), trace)
                else:
                    with self.assertRaises((self.env["FailClosed"], RuntimeError)):
                        self.env["merge_all"](self.clone, ["sync/synthetic"])
                    self.assertEqual(
                        resolved, ["a.md"] if scenario == "changes-between" else []
                    )
                    self.assertNotIn(("commit", "--no-edit"), trace)
                    self.assertNotIn(("merge", "--abort"), trace)
            if marker.exists():
                marker.unlink()

    def test_normal_knowledge_merge_commits_and_empty_merge_preserves_head(self):
        self.g(self.source, "checkout", "-qb", "sync/new")
        (self.source / "report.md").write_bytes(b"report\n")
        self.g(self.source, "add", ".")
        self.g(self.source, "commit", "-qm", "report")
        self.g(self.source, "checkout", "-q", "main")
        self.g(self.clone, "fetch", "origin")
        with self.env["_owned_clone"](self.clone, str(self.source)):
            lines, count = self.env["merge_all"](self.clone, ["sync/new"])
        self.assertEqual(count, 1)
        self.assertEqual((self.clone / "report.md").read_bytes(), b"report\n")
        # Independent tip with the same tree produces an empty merge and must not reset HEAD.
        self.g(self.source, "checkout", "-qb", "sync/same", "sync/new")
        self.g(self.source, "commit", "--allow-empty", "-qm", "same tree, new tip")
        self.g(self.source, "checkout", "-q", "main")
        self.g(self.clone, "fetch", "origin")
        tip = self.g(self.clone, "rev-parse", "HEAD")
        lines, count = self.env["merge_all"](self.clone, ["sync/same"])
        self.assertEqual(count, 0)
        self.assertEqual(self.g(self.clone, "rev-parse", "HEAD"), tip)
        self.assertFalse((self.clone / ".git/MERGE_HEAD").exists())


if __name__ == "__main__":
    unittest.main()
