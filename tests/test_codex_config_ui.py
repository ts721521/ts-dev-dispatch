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

    def post(self, values, path="/save"):
        data = urllib.parse.urlencode(values).encode()
        req = urllib.request.Request(f"{self.base}{path}?token=test-token", data=data)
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
        self.assertIn('id="recommend">加载本模式推荐', body)
        self.assertIn('id="defaults">恢复全部默认配置', body)
        self.assertIn('推荐 · LUNA / SOL', body)
        self.assertIn('推荐 · SOL / ASTRA', body)
        self.assertNotIn('>自动</option>', body)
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

    def test_recommended_draft_previews_without_writes_and_preserves_other_modes(self):
        customized = self.valid_form("flash-all")
        customized["worker_model"] = "gpt-6-astra"
        self.post(customized).read()
        self.post(self.valid_form("single-model")).read()
        paths = [Path(self.temp.name) / name for name in ("dispatch.json", "dispatch-mode.json")]
        before = [path.read_bytes() for path in paths]
        recommendation = self.valid_form("flash-all")
        preview = json.loads(self.post(recommendation, "/preview").read())
        self.assertEqual(preview["recommendations"]["worker"]["model"], "LUNA")
        self.assertIn("gpt-6-luna</td>", preview["rows"])
        self.assertEqual(before, [path.read_bytes() for path in paths])
        self.post(recommendation).read()
        stored = json.loads(paths[0].read_text())
        self.assertEqual(stored["modes"]["flash-all"]["worker"]["model"], "auto")
        self.assertIn("single-model", stored["modes"])

    def test_global_default_draft_resets_all_modes_only_after_save(self):
        customized = self.valid_form("single-model")
        customized["single_model"] = "gpt-6-astra"
        customized["reviewer_reasoning"] = "max"
        self.post(customized).read()
        paths = [Path(self.temp.name) / name for name in ("dispatch.json", "dispatch-mode.json")]
        before = [path.read_bytes() for path in paths]
        defaults = {**self.valid_form("tier"), "reset_all": "1"}
        self.post(defaults, "/preview").read()
        self.assertEqual(before, [path.read_bytes() for path in paths])
        self.post(defaults).read()
        config = self.ui.codex_runtime.load_config()
        self.assertEqual(config["single_model"], "gpt-6-sol")
        self.assertNotIn("single-model", config["modes"])
        self.assertEqual(self.ui.dispatch_mode.load_mode()["mode"], "tier")
        factory = self.ui.codex_runtime.validate_config({})
        for mode in self.ui.codex_runtime.MODES:
            for role in self.ui.codex_runtime.ROLES:
                for tier in ("T0", "T1", "T2", "T3"):
                    self.assertEqual(self.ui.codex_runtime.role_route(role, mode, tier, config=config),
                                     self.ui.codex_runtime.role_route(role, mode, tier, config=factory))

    def test_live_preview_uses_draft_slots_overrides_and_single_model(self):
        values = self.valid_form("single-model")
        values["single_model"] = "gpt-6-astra"
        values["reviewer_reasoning"] = "max"
        preview = json.loads(self.post(values, "/preview").read())
        self.assertNotIn("gpt-6-sol</td>", preview["rows"])
        self.assertIn("max</td>", preview["rows"])
        self.assertEqual(preview["recommendations"]["worker"]["model"], "ASTRA")
        self.assertFalse((Path(self.temp.name) / "dispatch.json").exists())

    def test_failed_reset_restores_both_files_and_keeps_reset_draft_for_retry(self):
        customized = self.valid_form("single-model")
        customized["single_model"] = "gpt-6-astra"
        customized["reviewer_reasoning"] = "max"
        self.post(customized).read()
        paths = [Path(self.temp.name) / name for name in ("dispatch.json", "dispatch-mode.json")]
        before = [path.read_bytes() for path in paths]
        defaults = {**self.valid_form("tier"), "reset_all": "1"}
        with mock.patch.object(self.ui.dispatch_mode, "set_mode", side_effect=OSError("mode file locked")), \
             self.assertRaises(urllib.error.HTTPError) as caught:
            self.post(defaults)
        body = caught.exception.read().decode("utf-8")
        self.assertEqual(before, [path.read_bytes() for path in paths])
        self.assertIn('name="reset_all" value="1"', body)
        self.assertIn("let dirty = true;", body)
        self.assertIn("当前已保存：D", body)
        self.assertIn('<option value="tier" selected>', body)
        self.post(defaults).read()
        self.assertNotIn("single-model", self.ui.codex_runtime.load_config()["modes"])
        for path in paths:
            path.unlink()
        with mock.patch.object(self.ui.dispatch_mode, "set_mode", side_effect=OSError("mode file locked")), \
             self.assertRaises(urllib.error.HTTPError):
            self.post(defaults)
        self.assertTrue(all(not path.exists() for path in paths))

    def test_failed_save_preserves_valid_mode_model_and_role_draft(self):
        self.post(self.valid_form()).read()
        draft = self.valid_form("flash-all")
        draft["standard_model"] = "gpt-6-astra"
        draft["worker_reasoning"] = "max"
        with mock.patch.object(self.ui.codex_runtime, "save_config", side_effect=OSError("config locked")), \
             self.assertRaises(urllib.error.HTTPError) as caught:
            self.post(draft)
        body = caught.exception.read().decode("utf-8")
        self.assertIn('<option value="flash-all" selected>', body)
        for field, value in (("standard_model", "gpt-6-astra"), ("worker_reasoning", "max")):
            self.assertRegex(body, f'(?s)<select name="{field}">(?:(?!</select>).)*<option value="{value}" selected>')
        self.assertIn("当前已保存：A", body)
        self.assertIn("let dirty = true;", body)

    def test_rollback_failure_is_reported_without_claiming_success(self):
        self.post(self.valid_form()).read()
        with mock.patch.object(self.ui.dispatch_mode, "set_mode", side_effect=OSError("mode locked")), \
             mock.patch.object(self.ui.tempfile, "NamedTemporaryFile", side_effect=OSError("restore locked")), \
             self.assertRaises(urllib.error.HTTPError) as caught:
            self.post(self.valid_form("single-model"))
        body = caught.exception.read().decode("utf-8")
        self.assertIn("mode locked", body)
        self.assertIn("原配置恢复未完成：dispatch.json", body)
        self.assertNotIn("已保存并全局生效", body)


if __name__ == "__main__":
    unittest.main()
