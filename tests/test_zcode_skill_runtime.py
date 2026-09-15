import importlib
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "platforms/zcode/skill/mb-dispatch/scripts"
CORE = ROOT / "src"


class _Transaction:
    def __init__(self, values):
        self.values = values

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def get(self, _table, key):
        return self.values.get(key)

    def put(self, _table, key, value):
        self.values[key] = value


class _Store:
    def __init__(self):
        self.values = {}

    def transaction(self):
        return _Transaction(self.values)


class LeanZCodeRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        names = (
            "api",
            "host_adapter",
            "mb_dispatch_core",
            "mb_dispatch_core.identity",
            "mb_dispatch_core.provider_routing",
            "mb_dispatch_core.state",
        )
        cls.previous_modules = {
            name: sys.modules.pop(name) for name in names if name in sys.modules
        }
        sys.path[:0] = [str(SCRIPTS), str(CORE)]
        cls.api = importlib.import_module("api")
        cls.host = importlib.import_module("host_adapter")

    @classmethod
    def tearDownClass(cls):
        for name in tuple(sys.modules):
            if name in {"host_adapter", "api"} or name.startswith("mb_dispatch_core"):
                sys.modules.pop(name, None)
        for name, module in cls.previous_modules.items():
            sys.modules[name] = module
        del sys.path[:2]

    def test_skill_references_only_existing_runtime_scripts(self):
        skill = (SCRIPTS.parent / "SKILL.md").read_text(encoding="utf-8")
        for name in ("precheck.py", "spawn.py", "api.py"):
            self.assertIn(name, skill)
            self.assertTrue((SCRIPTS / name).is_file())
        for removed in ("patrol.py", "appserver.py", "hud.py", "quota_state.py"):
            self.assertNotIn(removed, skill)
            self.assertFalse((SCRIPTS / removed).exists())

    def test_private_http_and_https_are_allowed(self):
        self.assertTrue(self.host._trusted_origin("http://192.168.3.2:8418/api/v1"))
        self.assertTrue(self.host._trusted_origin("http://127.0.0.1:8418"))
        self.assertTrue(self.host._trusted_origin("https://gitea.example/api/v1"))

    def test_public_http_and_embedded_credentials_are_rejected(self):
        self.assertFalse(self.host._trusted_origin("http://8.8.8.8/api/v1"))
        self.assertFalse(self.host._trusted_origin("http://user:pass@127.0.0.1"))

    def test_repeated_mutation_reconciles_without_second_write(self):
        store = _Store()
        calls = []

        def transport(operation):
            calls.append(operation)
            return 201, {"id": 7}

        kwargs = {
            "payload": {"body": "done"},
            "store": store,
            "reconcile": lambda _: (200, {"id": 7}),
            "operation_id": "issue-7-comment",
        }
        first = self.api.request(transport, "POST", "/comments", **kwargs)
        second = self.api.request(transport, "POST", "/comments", **kwargs)
        self.assertEqual(first, (201, {"id": 7}))
        self.assertEqual(second, (200, {"id": 7}))
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
