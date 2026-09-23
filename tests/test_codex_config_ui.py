from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "platforms/codex/dev-dispatch/source/pkg/mb-dispatch/scripts"


def load_ui():
    sys.path.insert(0, str(SCRIPTS))
    try:
        for name in ("codex_runtime", "dispatch_mode"):
            sys.modules.pop(name, None)
        spec = importlib.util.spec_from_file_location("codex_config_ui_test", SCRIPTS / "config_ui.py")
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.pop(0)


class CodexConfigUiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"CODEX_HOME": self.temp.name})
        self.env.start()
        self.ui = load_ui()
        self.server = self.ui.make_server(token="test-token")
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.env.stop()
        self.temp.cleanup()

    def get(self, path="/"):
        return urllib.request.urlopen(f"{self.base}{path}?token=test-token", timeout=3)

    def post(self, values):
        data = urllib.parse.urlencode(values).encode()
        req = urllib.request.Request(f"{self.base}/save?token=test-token", data=data)
        return urllib.request.urlopen(req, timeout=3)

    def valid_form(self, mode="tier"):
        values = {
            "active_mode": mode,
            "fast_model": "gpt-6-luna",
            "standard_model": "gpt-6-sol",
            "strong_model": "gpt-6-astra",
            "single_model": "gpt-6-sol",
        }
        for role in self.ui.codex_runtime.ROLES:
            values[f"{role}_model"] = "auto"
            values[f"{role}_reasoning"] = "auto"
        return values

    def test_page_is_global_codex_only_and_has_one_save_action(self):
        body = self.get().read().decode("utf-8")
        self.assertIn("Codex · dev-dispatch", body)
        self.assertIn("不按项目覆盖", body)
        self.assertIn("当前已保存：A · 均衡分级", body)
        self.assertIn("不能切换当前已经运行的 Codex 主会话", body)
        self.assertNotIn("轮次上限", body)
        self.assertEqual(body.count('<button type="submit">保存配置</button>'), 1)
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(f"{self.base}/", timeout=3)
        self.assertEqual(caught.exception.code, 403)

    def test_save_updates_active_mode_and_selected_role_rules(self):
        values = self.valid_form("flash-all")
        values["worker_model"] = "gpt-6-sol"
        values["worker_reasoning"] = "high"
        body = self.post(values).read().decode("utf-8")
        self.assertIn("已保存并全局生效", body)
        stored = json.loads((Path(self.temp.name) / "dispatch.json").read_text(encoding="utf-8"))
        self.assertEqual(stored["modes"]["flash-all"]["worker"], {"model": "gpt-6-sol", "reasoning": "high"})
        mode = json.loads((Path(self.temp.name) / "dispatch-mode.json").read_text(encoding="utf-8"))
        self.assertEqual(mode["mode"], "flash-all")

    def test_invalid_save_does_not_mutate_either_file(self):
        self.post(self.valid_form("tier")).read()
        config_path = Path(self.temp.name) / "dispatch.json"
        mode_path = Path(self.temp.name) / "dispatch-mode.json"
        before = (config_path.read_bytes(), mode_path.read_bytes())
        values = self.valid_form("flash-all")
        values["worker_model"] = "deepseek-flash"
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post(values)
        self.assertEqual(caught.exception.code, 400)
        self.assertEqual(before, (config_path.read_bytes(), mode_path.read_bytes()))

    def test_d_rejects_role_model_override_and_preview_stays_pinned(self):
        values = self.valid_form("single-model")
        values["worker_model"] = "gpt-6-astra"
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post(values)
        self.assertEqual(caught.exception.code, 400)
        values["worker_model"] = "auto"
        values["worker_reasoning"] = "high"
        body = self.post(values).read().decode("utf-8")
        self.assertIn("D 模式固定使用上方单模型", body)
        self.assertIn("执行 T0", body)
        self.assertIn("复杂任务 T3", body)
        self.assertIn("独立审查 T1", body)
        self.assertIn("独立审查 T3", body)
        self.assertNotIn("gpt-6-luna</td>", body)
        self.assertNotIn("gpt-6-astra</td>", body)


if __name__ == "__main__":
    unittest.main()
