from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import threading
import types
from pathlib import Path
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
NATIVE = (
    ROOT
    / "platforms/zcode/overlays/0.2.0-dev.1/native/project/.zcode/skills/mb-dispatch"
)
GENERIC = ROOT / "platforms/zcode/overlays/0.2.0-dev.1/generic/payload/mb-dispatch"
LEGACY_HASHES = {
    "sources/legacy/native/scripts/patrol.py": "abff8a2f5277b736e1d9619e081a3730899a352977692628320678c5a205a759",
    "sources/legacy/native/scripts/hud.py": "9b2fdb6df08e0d3a374baff59dc2c740e19e85cec9d66b6c5e23265093b412e9",
    "sources/legacy/native/scripts/huddata.py": "0b78cc75dfdce03fcfead96137e7454ab6b99c68636e0a88c7133f075cb5e523",
    "sources/legacy/generic-zip/mb-dispatch/scripts/patrol.py": "82af3a8378aaa5cf1b15cb6c52579dd3e655bf9b577816d202c7c384c140f1e9",
    "sources/legacy/generic-zip/mb-dispatch/scripts/hud.py": "fd13e4e82ccf01745acab88df12a5a241338b5202b76e495603fb8fa0c5fc3cb",
    "sources/legacy/generic-zip/mb-dispatch/scripts/huddata.py": "605111ca5140c7e7579072cfda4e67f076570bcb90651d84b089e578f8c18b5b",
}


def purge_external_core() -> None:
    source_root = (ROOT / "src").resolve()
    for name, module in tuple(sys.modules.items()):
        if name != "mb_dispatch_core" and not name.startswith("mb_dispatch_core."):
            continue
        module_file = getattr(module, "__file__", None)
        if module_file is None or not Path(module_file).resolve().is_relative_to(source_root):
            sys.modules.pop(name, None)


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class Transaction:
    def __init__(self, values):
        self.values = values

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def put(self, domain, key, value):
        self.values[(domain, key)] = value

    def get(self, domain, key):
        return self.values.get((domain, key))


class Snapshot:
    def __init__(self, values):
        self.values = values

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def get(self, domain, key):
        return self.values.get((domain, key))


class Store:
    def __init__(self):
        self.values = {}
        self.snapshot_count = 0

    def transaction(self):
        return Transaction(self.values)

    def get(self, domain, key):
        return self.values.get((domain, key))

    def snapshot(self):
        self.snapshot_count += 1
        return Snapshot(self.values)


def generation(patrol, revision=1):
    return patrol.Generation(
        "1" * 64,
        "2" * 64,
        "zcode-native-0.2.0-dev.1",
        revision,
        "3" * 64,
        "4" * 64,
        "5" * 64,
    )


def test_legacy_dispatcher_fixtures_remain_byte_pinned():
    for relative, expected in LEGACY_HASHES.items():
        assert hashlib.sha256((ROOT / relative).read_bytes()).hexdigest() == expected


@pytest.mark.parametrize("root", [NATIVE, GENERIC])
def test_plan_cache_avoids_duplicate_board_scan(root):
    patrol = load(f"patrol_{root.parent.name}", root / "scripts/patrol.py")
    board = {
        "1": {"status": "done"},
        "2": {"status": "queued", "depends_on": ["1"]},
        "3": {"status": "review"},
    }
    cache = patrol.PlanCache()
    if root == GENERIC:
        with mock.patch.object(patrol, "plan_cycle", wraps=patrol.plan_cycle) as build:
            first = cache.get(generation(patrol), board, {})
            second = cache.get(generation(patrol), {}, {})
            third = cache.get(generation(patrol, 2), board, {})
        assert build.call_count == 2
        assert first is second
        assert first == third == {"spawn": ("2",), "review": ("3",)}
    else:
        build = mock.Mock(return_value={"spawn": ("2",), "review": ("3",)})
        first = cache.get(generation(patrol), build)
        second = cache.get(generation(patrol), build)
        cache.get(generation(patrol, 2), build)
        assert build.call_count == 2
        assert first is second


@pytest.mark.parametrize("root,prefix", [(NATIVE, "native"), (GENERIC, "generic")])
def test_cycle_and_sentinel_keep_transactional_task_identity(root, prefix):
    patrol = load(f"patrol_state_{prefix}", root / "scripts/patrol.py")
    store = Store()
    if prefix == "native":
        gen = generation(patrol)
        result = patrol.run_cycle(
            store,
            "c1",
            {"work": "review"},
            lambda plan: plan["work"],
            owner_id="owner-1",
            generation=gen,
            current_generation=lambda: gen,
        )
    else:

        class Adapter:
            def run(self, plan):
                return plan

        result = patrol.run_cycle(
            store,
            "c1",
            {"1": {"status": "review"}},
            {},
            Adapter(),
            owner_id="owner-1",
            generation=(gen := generation(patrol)),
            current_generation=lambda: gen,
        )
    assert result
    assert store.values[("heartbeat", f"{prefix}/patrol/c1")]["status"] == "completed"
    health = patrol.run_sentinel(store, lambda: {"status": "healthy", "generation": 7})
    assert health["status"] == "healthy"
    assert (
        store.values[("heartbeat", "zcode.mb-dispatch.patrol-sentinel")]["generation"]
        == 7
    )


def test_native_snapshot_and_code_stamp_cache_are_generation_bounded():
    huddata = load("native_huddata_production", NATIVE / "scripts/huddata.py")
    store = Store()
    store.values[("runs", "r1")] = {"status": "running"}
    cache = huddata.SnapshotCache()
    patrol_gen = load("patrol_native_generation", NATIVE / "scripts/patrol.py")
    first = cache.read(store, {"runs": ("r1",)}, generation(patrol_gen))
    second = cache.read(store, {"runs": ("r1",)}, generation(patrol_gen))
    cache.read(store, {"runs": ("r1",)}, generation(patrol_gen, 2))
    assert first is second
    assert store.snapshot_count == 2

    scripts = NATIVE / "scripts"
    spawn = types.ModuleType("spawn")
    spawn.BranchSpecError = ValueError
    spawn.worktree_dirname = lambda branch: branch
    with mock.patch.dict(sys.modules, {"spawn": spawn}):
        hud = load("native_hud_production", scripts / "hud.py")
    stamps = hud.CodeStampCache()
    with mock.patch.object(hud, "_code_stamp", return_value="a" * 64) as calculate:
        assert (
            stamps.get(
                generation(load("patrol_hud_gen", NATIVE / "scripts/patrol.py")),
                scripts,
            )
            == "a" * 64
        )
        assert (
            stamps.get(
                generation(load("patrol_hud_gen2", NATIVE / "scripts/patrol.py")),
                scripts,
            )
            == "a" * 64
        )
        assert (
            stamps.get(
                generation(load("patrol_hud_gen3", NATIVE / "scripts/patrol.py"), 2),
                scripts,
            )
            == "a" * 64
        )
    assert calculate.call_count == 2


@pytest.mark.parametrize("root,prefix", [(NATIVE, "native"), (GENERIC, "generic")])
def test_cycle_claim_prevents_duplicate_side_effect(root, prefix):
    patrol = load(f"patrol_claim_{prefix}", root / "scripts/patrol.py")
    store = Store()
    gen = generation(patrol)
    calls = []
    if prefix == "native":
        invoke = lambda: patrol.run_cycle(
            store,
            "same",
            {},
            lambda _p: calls.append(1),
            owner_id="o",
            generation=gen,
            current_generation=lambda: gen,
        )
    else:
        adapter = types.SimpleNamespace(run=lambda _p: calls.append(1))
        invoke = lambda: patrol.run_cycle(
            store,
            "same",
            {},
            {},
            adapter,
            owner_id="o",
            generation=gen,
            current_generation=lambda: gen,
        )
    invoke()
    with pytest.raises(RuntimeError):
        invoke()
    assert calls == [1]


def test_hud_kill_requires_full_process_identity():
    spawn = types.ModuleType("spawn")
    spawn.BranchSpecError = ValueError
    spawn.worktree_dirname = lambda b: b
    with mock.patch.dict(sys.modules, {"spawn": spawn}):
        hud = load("hud_identity", NATIVE / "scripts/hud.py")
    expected = hud.ProcessIdentity(
        9, "created", "a" * 64, "b" * 64, "session", "c" * 64
    )
    killed = []
    hud._kill_hud_procs((expected,), lambda _pid: expected, killed.append)
    assert killed == [9]
    with pytest.raises(hud.HudError):
        hud._kill_hud_procs(
            (expected,),
            lambda _pid: hud.ProcessIdentity(
                9, "other", "a" * 64, "b" * 64, "session", "c" * 64
            ),
            killed.append,
        )


def test_plan_cache_has_one_refresh_owner_under_concurrency():
    patrol = load("patrol_concurrent", NATIVE / "scripts/patrol.py")
    cache = patrol.PlanCache()
    gen = generation(patrol)
    calls = []
    results = []

    def build():
        calls.append(1)
        return {"ok": True}

    threads = [
        threading.Thread(target=lambda: results.append(cache.get(gen, build)))
        for _ in range(20)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(calls) == 1 and len(results) == 20


def test_completed_write_failure_is_uncertain_not_failed():
    patrol = load("patrol_uncertain", NATIVE / "scripts/patrol.py")
    gen = generation(patrol)

    class FailingStore(Store):
        def __init__(self):
            super().__init__()
            self.count = 0

        def transaction(self):
            self.count += 1
            if self.count == 2:
                raise RuntimeError("disk")
            return super().transaction()

    store = FailingStore()
    calls = []
    with pytest.raises(RuntimeError, match="outcome uncertain"):
        patrol.run_cycle(
            store,
            "u1",
            {},
            lambda _p: calls.append(1),
            owner_id="o",
            generation=gen,
            current_generation=lambda: gen,
        )
    assert calls == [1]
    assert store.values[("heartbeat", "native/patrol/u1")]["status"] == "claimed"


def test_native_stale_generation_claim_never_reaches_mutation():
    patrol = load("patrol_stale_generation", NATIVE / "scripts/patrol.py")
    planned = generation(patrol)
    current = generation(patrol, 2)
    store = Store()
    calls = []
    with pytest.raises(RuntimeError, match="operation failed"):
        patrol.run_cycle(
            store,
            "stale",
            {},
            lambda _p: calls.append(1),
            owner_id="o",
            generation=planned,
            current_generation=lambda: current,
        )
    assert calls == []
    assert store.values[("heartbeat", "native/patrol/stale")]["status"] == "claimed"


def test_native_manual_cli_binds_explicit_state_site_and_fixed_observe_command(capsys):
    purge_external_core()
    from mb_dispatch_core import identity, state

    patrol = load("patrol_native_cli", NATIVE / "scripts/patrol.py")
    site_url = "https://example.com/owner/repo"
    site = identity.parse_site_identity(site_url, platform="zcode")
    namespace = identity.derive_consumer_namespaces(site, "state-v1")["state"]
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary).resolve()
        created = state.StateStore.create(root, namespace)
        created.close()
        code = patrol.main(
            [
                "--runner",
                "cycle",
                "--skill-root",
                str(NATIVE),
                "--state-root",
                str(root),
                "--site-url",
                site_url,
                "--release-id",
                "zcode-native-0.2.0-dev.1",
                "--pointer-revision",
                "1",
                "--config-sha256",
                "2" * 64,
                "--pointer-sha256",
                "3" * 64,
                "--task-sha256",
                "4" * 64,
                "--source-sha256",
                "5" * 64,
                "--cycle-id",
                "manual-1",
                "--owner-id",
                "operator",
                "--plan-json",
                '{"review":["1"]}',
            ]
        )
        assert code == 0
        assert json.loads(capsys.readouterr().out) == {
            "command": "observe",
            "plan": {"review": ["1"]},
        }
        reopened = state.StateStore.open(root, namespace)
        with reopened.snapshot() as snapshot:
            heartbeat = snapshot.get("heartbeat", "native/patrol/manual-1")
        reopened.close()
        assert heartbeat["status"] == "completed"


def test_native_business_adapter_fake_gitea_launcher_review_recover_housekeep_e2e():
    patrol = load("patrol_business", NATIVE / "scripts/patrol.py")
    store = Store()
    gen = generation(patrol)
    calls = []
    issues = [
        {"number": 1, "labels": ["S-已合"], "body": ""},
        {"number": 2, "labels": ["S-排队"], "body": "depends_on: 1"},
        {"number": 3, "labels": ["S-审查"], "body": ""},
        {"number": 4, "labels": ["S-执行"], "body": ""},
    ]

    class Gitea:
        def get(self, path):
            return (
                (200, [{"body": "delivery receipt", "diff_sha256": "a" * 64}])
                if "/3/comments" in path
                else (200, issues)
            )

    adapter = patrol.BusinessAdapter(
        Gitea(),
        "owner/repo",
        lambda n: calls.append(("spawn", n)),
        lambda n, c: calls.append(("review", n)),
        lambda n: calls.append(("recover", n)),
        lambda: calls.append(("housekeep", 0)),
        lambda n, c: any(
            "delivery receipt" in item.get("body", "")
            and len(item.get("diff_sha256", "")) == 64
            for item in c
        ),
        lambda: False,
        lambda n: "crashed" if n == "4" else None,
    )
    result = patrol.run_business_cycle(
        store,
        "business-1",
        adapter,
        owner_id="owner",
        generation=gen,
        current_generation=lambda: gen,
    )
    assert result == {
        "spawn": ["2"],
        "review": ["3"],
        "recover": ["4"],
        "housekeep": True,
    }
    assert calls == [("spawn", 2), ("review", 3), ("recover", 4), ("housekeep", 0)]


def test_native_business_adapter_writer_drain_blocks_all_side_effects():
    patrol = load("patrol_business_drain", NATIVE / "scripts/patrol.py")
    store = Store()
    gen = generation(patrol)
    calls = []

    class Gitea:
        def get(self, path):
            return 200, [{"number": 2, "labels": ["S-排队"], "body": ""}]

    adapter = patrol.BusinessAdapter(
        Gitea(),
        "owner/repo",
        lambda n: calls.append(n),
        lambda *a: None,
        lambda n: None,
        lambda: None,
        lambda *a: True,
        lambda: True,
        lambda n: None,
    )
    with pytest.raises(RuntimeError):
        patrol.run_business_cycle(
            store,
            "drain",
            adapter,
            owner_id="owner",
            generation=gen,
            current_generation=lambda: gen,
        )
    assert calls == []


def test_native_business_launcher_failure_is_unknown_and_claim_prevents_retry():
    patrol = load("patrol_business_unknown", NATIVE / "scripts/patrol.py")
    store = Store()
    gen = generation(patrol)
    calls = []

    class Gitea:
        def get(self, path):
            return 200, [{"number": 2, "labels": ["S-排队"], "body": ""}]

    def launcher(number):
        calls.append(number)
        raise TimeoutError("after send")

    adapter = patrol.BusinessAdapter(
        Gitea(),
        "owner/repo",
        launcher,
        lambda *a: None,
        lambda n: None,
        lambda: None,
        lambda *a: True,
        lambda: False,
        lambda n: None,
    )
    with pytest.raises(RuntimeError, match="outcome uncertain"):
        patrol.run_business_cycle(
            store,
            "unknown",
            adapter,
            owner_id="owner",
            generation=gen,
            current_generation=lambda: gen,
        )
    with pytest.raises(RuntimeError):
        patrol.run_business_cycle(
            store,
            "unknown",
            adapter,
            owner_id="owner",
            generation=gen,
            current_generation=lambda: gen,
        )
    assert calls == [2]


def test_business_cycle_resume_does_not_repeat_spawn_after_review_rc7():
    patrol = load("patrol_business_resume", NATIVE / "scripts/patrol.py")
    store = Store()
    gen = generation(patrol)
    calls = []
    reviews = [7, 0]

    class Gitea:
        def get(self, path):
            if path.endswith("comments?limit=20"):
                return 200, [{"body": "evidence"}]
            return 200, [
                {"number": 2, "labels": ["S-排队"], "body": ""},
                {"number": 3, "labels": ["S-审查"], "body": ""},
            ]

    adapter = patrol.BusinessAdapter(
        Gitea(), "owner/repo",
        lambda number: calls.append(("spawn", number)) or types.SimpleNamespace(returncode=0),
        lambda number, _comments: calls.append(("review", number)) or types.SimpleNamespace(
            returncode=reviews.pop(0)),
        lambda _number: types.SimpleNamespace(returncode=0),
        lambda: types.SimpleNamespace(returncode=0), lambda *_args: True,
        lambda: False, lambda _number: "", lambda *_args: False,
    )
    for attempt in range(2):
        if attempt == 0:
            with pytest.raises(RuntimeError):
                patrol.run_business_cycle(store, "resume-1", adapter, owner_id="owner",
                                          generation=gen, current_generation=lambda: gen)
        else:
            patrol.run_business_cycle(store, "resume-1", adapter, owner_id="owner",
                                      generation=gen, current_generation=lambda: gen)
    assert calls == [("spawn", 2), ("review", 3), ("review", 3)]


def test_unknown_action_reconciles_succeeded_or_absent_without_blind_repeat():
    patrol = load("patrol_business_reconcile", NATIVE / "scripts/patrol.py")
    for outcome, expected_calls in (("succeeded", 1), ("absent", 2)):
        store = Store()
        calls = []
        def launch(_number, calls=calls):
            calls.append(1)
            if len(calls) == 1:
                raise TimeoutError
            return types.SimpleNamespace(returncode=0)
        adapter = patrol.BusinessAdapter(
            object(), "owner/repo", launch,
            lambda *_args: types.SimpleNamespace(returncode=0),
            lambda *_args: types.SimpleNamespace(returncode=0),
            lambda: types.SimpleNamespace(returncode=0), lambda *_args: True,
            lambda: False, lambda _number: "",
            lambda kind, number, outcome=outcome: outcome,
        )
        with pytest.raises(RuntimeError):
            adapter.run({"spawn": ("2",), "review": (), "recover": ()},
                        store=store, cycle_id="cycle-1")
        result = adapter.run({"spawn": ("2",), "review": (), "recover": ()},
                             store=store, cycle_id="cycle-1")
        assert len(calls) == expected_calls
        assert result["housekeep"] is True


def test_writer_heartbeat_identity_ttl_fails_closed_then_expires_without_permanent_drain():
    patrol = load("patrol_writer_ttl", NATIVE / "scripts/patrol.py")
    store = Store()
    site_key = "a" * 64
    with pytest.raises(RuntimeError):
        patrol.writer_active(store, site_key, now=10)
    value = patrol.record_writer_heartbeat(store, "writer-1", site_key, 5, now=10)
    assert value["writer_id"] == "writer-1"
    assert patrol.writer_active(store, site_key, now=14)
    with pytest.raises(RuntimeError):
        patrol.writer_active(store, site_key, now=16)
    assert patrol.writer_active(store, site_key, now=17) is False


def test_native_windows_hud_process_wiring_inspects_starts_and_terminates_bound_identity():
    spawn = types.ModuleType("spawn")
    spawn.BranchSpecError = ValueError
    spawn.worktree_dirname = lambda branch: branch
    with mock.patch.dict(sys.modules, {"spawn": spawn}):
        hud = load("native_hud_windows", NATIVE / "scripts/hud.py")
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        image = root / "hud.exe"
        image.write_bytes(b"hud")
        command = f'"{image}" --site-key ' + "a" * 64
        response = types.SimpleNamespace(stdout=json.dumps({
            "ProcessId": 7, "CreationDate": "20260914120000.000000+480",
            "ExecutablePath": str(image), "CommandLine": command, "SessionId": 2,
        }))
        starts, kills = [], []
        with mock.patch.object(hud.os, "name", "nt"):
            identity = hud.windows_process_inspect(
                7, "a" * 64, runner=lambda *_args, **_kwargs: response)
            hud.windows_process_start((str(image), "--site-key", "a" * 64), root,
                "a" * 64, popen=lambda *args, **kwargs: starts.append((args, kwargs)))
            hud.windows_process_terminate(7, killer=lambda *args: kills.append(args))
        assert identity.pid == 7 and identity.site_key == "a" * 64
        assert starts[0][1]["cwd"] == root
        assert starts[0][1]["env"]["MB_DISPATCH_PLATFORM"] == "zcode"
        assert kills == [(7, hud.signal.SIGTERM)]


def test_generic_snapshot_cache_reads_once_per_generation():
    package = types.ModuleType("mb_dispatch_core")
    state = types.ModuleType("mb_dispatch_core.state")
    state.StateStore = Store
    state.StateError = RuntimeError
    package.state = state
    with mock.patch.dict(
        sys.modules,
        {"mb_dispatch_core": package, "mb_dispatch_core.state": state},
    ):
        huddata = load("generic_huddata_production", GENERIC / "scripts/huddata.py")
    store = Store()
    store.values[("metrics", "position")] = {"x": "4", "y": "8"}
    cache = huddata.SnapshotCache()
    patrol = load("patrol_generic_generation", GENERIC / "scripts/patrol.py")
    first = cache.read(store, {"metrics": ("position",)}, generation(patrol))
    second = cache.read(store, {"metrics": ("position",)}, generation(patrol))
    cache.read(store, {"metrics": ("position",)}, generation(patrol, 2))
    assert first is second
    assert first["metrics"]["position"] == {"x": "4", "y": "8"}
    assert store.snapshot_count == 2


@pytest.mark.parametrize("root", [NATIVE, GENERIC])
def test_task_registration_defaults_to_read_only_plan(root):
    script = root / "ops/register-patrol-sentinel-task.ps1"
    result = subprocess.run(
        [
            "pwsh",
            "-NoProfile",
            "-File",
            str(script),
            "-SkillRoot",
            str(root),
            "-StateRoot",
            str(root),
            "-SiteUrl",
            "https://example.com/owner/repo",
            "-ReleaseId",
            "zcode-generic-0.2.0-dev.1"
            if root == GENERIC
            else "zcode-native-0.2.0-dev.1",
            "-PointerRevision",
            "1",
            "-ConfigSha256",
            "1" * 64,
            "-PointerSha256",
            "2" * 64,
            "-TaskSha256",
            "3" * 64,
            "-SourceSha256",
            "4" * 64,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    plan = json.loads(result.stdout)
    assert plan["Platform"] == "zcode"
    assert plan["TaskName"] == "zcode.mb-dispatch.patrol-sentinel"
    assert plan["SkillRoot"] == str(root.resolve())
    assert len(plan["XmlSha256"]) == 64
    assert plan["ActionCount"] == plan["TriggerCount"] == 1
    text = script.read_text(encoding="utf-8")
    assert "if(-not $Apply)" in text
    assert "UNCHANGED $TaskName" in text
    assert "&$RegisterTaskXml" in text
    assert "&$UnregisterTask" in text
    assert "[IO.FileMode]::CreateNew" in text
    assert "[IO.FileShare]::None" in text
    assert "$backupStream.Flush($true)" in text
    assert "Test-Path -LiteralPath $backup" not in text
    assert "&$RegisterTaskXml $TaskName $currentRaw" in text


@pytest.mark.parametrize(
    "path",
    [
        NATIVE / "ops/patrol-sentinel.cmd",
        NATIVE / "ops/patrol-sentinel.vbs",
        GENERIC / "ops/patrol-sentinel.cmd",
        GENERIC / "ops/patrol-sentinel.vbs",
        GENERIC.parent / "machine-ops/patrol-gate.cmd",
        GENERIC.parent / "machine-ops/patrol-gate.vbs",
    ],
)
def test_launch_wrappers_are_relative_and_injected(path):
    text = path.read_text(encoding="utf-8")
    assert "blocked" not in text.lower()
    assert "C:\\" not in text
    assert (
        "patrol-runner" in text
        or "patrol-sentinel.cmd" in text
        or "patrol-gate.cmd" in text
    )
