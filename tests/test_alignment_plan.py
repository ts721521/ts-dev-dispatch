import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "alignment_plan", Path(__file__).resolve().parents[1] / "tools/alignment_plan.py"
)
alignment = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(alignment)


def metadata(label: str, size: int = 1):
    return {"sha256": hashlib.sha256(label.encode()).hexdigest(), "size": size}


def manifest(files, target="native", source_path="C:/must/not/be/read"):
    return {
        "schema": 1,
        "sources": {
            target: {"source_path": source_path, "files": files},
            "installed" if target != "installed" else "unpacked": {
                "files": {"ignored.txt": metadata("ignored")}
            },
        },
    }


class AlignmentPlanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def plan(self, base, ours, theirs, target="native"):
        return alignment.build_plan(
            manifest(base, target), manifest(ours, target), manifest(theirs, target), target
        )

    def test_add_modify_delete_combinations(self):
        a, b, c = metadata("a"), metadata("b"), metadata("c")
        base = {
            "unchanged": a, "ours-modified": a, "theirs-modified": a,
            "converged-modified": a, "conflicting-modified": a,
            "ours-deleted": a, "theirs-deleted": a, "converged-deleted": a,
            "delete-modify-conflict": a,
        }
        ours = {
            "unchanged": a, "ours-modified": b, "theirs-modified": a,
            "converged-modified": b, "conflicting-modified": b,
            "theirs-deleted": a, "delete-modify-conflict": b,
            "ours-added": b, "converged-added": b, "conflicting-added": b,
        }
        theirs = {
            "unchanged": a, "ours-modified": a, "theirs-modified": b,
            "converged-modified": b, "conflicting-modified": c,
            "ours-deleted": a,
            "theirs-added": b, "converged-added": b, "conflicting-added": c,
        }
        plan = self.plan(base, ours, theirs)
        actual = {entry["path"]: entry["classification"] for entry in plan["files"]}
        self.assertEqual(actual, {
            "conflicting-added": "conflict",
            "conflicting-modified": "conflict",
            "converged-added": "converged",
            "converged-deleted": "converged",
            "converged-modified": "converged",
            "delete-modify-conflict": "conflict",
            "ours-added": "ours-only",
            "ours-deleted": "ours-only",
            "ours-modified": "ours-only",
            "theirs-added": "theirs-only",
            "theirs-deleted": "theirs-only",
            "theirs-modified": "theirs-only",
            "unchanged": "unchanged",
        })
        self.assertEqual(plan["conflicts"], 3)
        self.assertFalse(plan["deployment_allowed"])

    def test_output_is_deterministic_and_summarizes_each_tree(self):
        a, b = metadata("a", 4), metadata("b", 7)
        first = self.plan({"z": b, "a": a}, {"a": a, "z": b}, {"z": b, "a": a})
        second = self.plan({"a": a, "z": b}, {"z": b, "a": a}, {"a": a, "z": b})
        self.assertEqual(first, second)
        self.assertEqual(first["trees"]["base"]["file_count"], 2)
        self.assertEqual(first["trees"]["base"]["total_size"], 11)
        self.assertEqual([item["path"] for item in first["files"]], ["a", "z"])

    def test_rejects_unsafe_paths_and_case_collisions(self):
        unsafe = [
            "/absolute", "../escape", "a/../escape", "a\\b", "C:/drive",
            "file:stream", "a//b", "a/./b", "CON", "dir/lpt9.txt", "trail.",
            "bad<name", 'bad"name', "bad>name", "bad|name", "bad?name", "bad*name",
            "COM¹", "com².txt", "dir/LPT³.log",
        ]
        for path in unsafe:
            with self.subTest(path=path), self.assertRaises(alignment.PlanError):
                self.plan({path: metadata("a")}, {}, {})
        with self.assertRaises(alignment.PlanError):
            self.plan({"Readme.md": metadata("a"), "README.md": metadata("b")}, {}, {})
        with self.assertRaises(alignment.PlanError):
            self.plan({"A/x": metadata("a"), "a/y": metadata("b")}, {}, {})
        with self.assertRaises(alignment.PlanError):
            self.plan({"a": metadata("a"), "a/b": metadata("b")}, {}, {})

    def test_cross_tree_structural_collisions_block_plan(self):
        case_plan = self.plan(
            {}, {"A/x": metadata("a")}, {"a/y": metadata("b")}
        )
        self.assertEqual(case_plan["conflicts"], 2)
        self.assertEqual(
            case_plan["structural_conflicts"],
            [{"left": "A/x", "reason": "case-collision", "right": "a/y"}],
        )
        self.assertEqual(
            {entry["classification"] for entry in case_plan["files"]}, {"conflict"}
        )

        hierarchy_plan = self.plan(
            {}, {"a": metadata("a")}, {"a/b": metadata("b")}
        )
        self.assertEqual(hierarchy_plan["conflicts"], 2)
        self.assertEqual(
            hierarchy_plan["structural_conflicts"],
            [{"left": "a", "reason": "file-directory-collision", "right": "a/b"}],
        )

    def test_content_conflict_conditionally_blocks_related_path(self):
        a, b, c = metadata("a"), metadata("b"), metadata("c")
        plan = self.plan(
            {"a": a},
            {"a": b},
            {"a/b": c},
        )
        self.assertEqual(plan["conflicts"], 2)
        self.assertEqual(
            plan["structural_conflicts"],
            [{
                "left": "a",
                "reason": "conditional-file-directory-collision",
                "right": "a/b",
            }],
        )
        self.assertEqual(
            {entry["path"]: entry["classification"] for entry in plan["files"]},
            {"a": "conflict", "a/b": "conflict"},
        )

    def test_rejects_schema_and_bad_metadata(self):
        bad_metadata = [
            {"sha256": "A" * 64, "size": 1},
            {"sha256": "0" * 63, "size": 1},
            {"sha256": "0" * 64, "size": -1},
            {"sha256": "0" * 64, "size": True},
            {"sha256": "0" * 64, "size": 1, "source_path": "ignored"},
        ]
        for value in bad_metadata:
            with self.subTest(value=value), self.assertRaises(alignment.PlanError):
                self.plan({"file": value}, {}, {})
        bad = manifest({})
        bad["schema"] = 2
        with self.assertRaises(alignment.PlanError):
            alignment.build_plan(bad, manifest({}), manifest({}), "native")

    def test_same_hash_with_different_size_is_invalid(self):
        digest = "0" * 64
        with self.assertRaises(alignment.PlanError):
            self.plan(
                {"file": {"sha256": digest, "size": 1}},
                {"file": {"sha256": digest, "size": 2}},
                {},
            )

    def test_selected_target_only_and_source_path_is_never_read(self):
        absent = self.root / "does-not-exist"
        base = manifest({"selected": metadata("a")}, "unpacked", str(absent))
        ours = manifest({"selected": metadata("a")}, "unpacked", str(absent))
        theirs = manifest({"selected": metadata("a")}, "unpacked", str(absent))
        for item in (base, ours, theirs):
            item["sources"]["native"] = {"files": {"../ignored": "invalid"}}
        plan = alignment.build_plan(base, ours, theirs, "unpacked")
        self.assertEqual(plan["counts"]["unchanged"], 1)
        self.assertNotIn("source_path", json.dumps(plan))

    def write(self, name, data):
        path = self.root / name
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def run_cli(self, base, ours, theirs, target="native"):
        paths = [self.write(name, data) for name, data in (
            ("base.json", base), ("ours.json", ours), ("theirs.json", theirs)
        )]
        return subprocess.run(
            [sys.executable, str(Path(alignment.__file__)),
             "--base", str(paths[0]), "--ours", str(paths[1]),
             "--theirs", str(paths[2]), "--target", target],
            capture_output=True, text=True, timeout=30, check=False,
        )

    def test_cli_exit_codes_input_hashes_and_no_output_option(self):
        clean = self.run_cli(manifest({}), manifest({}), manifest({}))
        self.assertEqual(clean.returncode, 0)
        output = json.loads(clean.stdout)
        self.assertEqual(set(output["inputs"]), {"base", "ours", "theirs"})
        self.assertTrue(all(len(value) == 64 for value in output["inputs"].values()))
        self.assertEqual(output["host_attribution"], "pending")
        self.assertIn("content bytes are not verified", output["comparison_scope"])

        conflict = self.run_cli(
            manifest({"file": metadata("a")}),
            manifest({"file": metadata("b")}),
            manifest({"file": metadata("c")}),
        )
        self.assertEqual(conflict.returncode, 1)
        self.assertEqual(json.loads(conflict.stdout)["conflicts"], 1)

        sentinel = "SECRET_ARG_SENTINEL"
        unknown = subprocess.run(
            [sys.executable, str(Path(alignment.__file__)), "--output", sentinel],
            capture_output=True, text=True, timeout=30, check=False,
        )
        self.assertEqual(unknown.returncode, 2)
        self.assertEqual(unknown.stdout, "")
        self.assertEqual(unknown.stderr.strip(), "alignment plan invalid")
        self.assertNotIn(sentinel, unknown.stderr)

        invalid_target = subprocess.run(
            [sys.executable, str(Path(alignment.__file__)),
             "--base", "base.json", "--ours", "ours.json", "--theirs", "theirs.json",
             "--target", sentinel],
            capture_output=True, text=True, timeout=30, check=False,
        )
        self.assertEqual(invalid_target.returncode, 2)
        self.assertEqual(invalid_target.stdout, "")
        self.assertEqual(invalid_target.stderr.strip(), "alignment plan invalid")
        self.assertNotIn(sentinel, invalid_target.stderr)

    def test_duplicate_json_key_and_invalid_input_exit_two_without_echo(self):
        duplicate = self.root / "duplicate.json"
        duplicate.write_text(
            '{"schema":1,"schema":1,"sources":{"native":{"files":{}}}}',
            encoding="utf-8",
        )
        valid = self.write("valid.json", manifest({}))
        result = subprocess.run(
            [sys.executable, str(Path(alignment.__file__)),
             "--base", str(duplicate), "--ours", str(valid),
             "--theirs", str(valid), "--target", "native"],
            capture_output=True, text=True, timeout=30, check=False,
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr.strip(), "alignment plan invalid")
        self.assertNotIn("schema", result.stderr)

    def test_deeply_nested_json_exits_two_without_traceback(self):
        deep = self.root / "deep.json"
        deep.write_text("[" * 2000 + "]" * 2000, encoding="utf-8")
        valid = self.write("valid.json", manifest({}))
        result = subprocess.run(
            [sys.executable, str(Path(alignment.__file__)),
             "--base", str(deep), "--ours", str(valid),
             "--theirs", str(valid), "--target", "native"],
            capture_output=True, text=True, timeout=30, check=False,
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr.strip(), "alignment plan invalid")
        self.assertNotIn("Traceback", result.stderr)

    def test_surrogate_path_exits_two_without_traceback(self):
        surrogate = self.root / "surrogate.json"
        surrogate.write_bytes(
            b'{"schema":1,"sources":{"native":{"files":{"\\ud800":'
            b'{"sha256":"0000000000000000000000000000000000000000000000000000000000000000",'
            b'"size":0}}}}}'
        )
        valid = self.write("valid.json", manifest({}))
        result = subprocess.run(
            [sys.executable, str(Path(alignment.__file__)),
             "--base", str(surrogate), "--ours", str(valid),
             "--theirs", str(valid), "--target", "native"],
            capture_output=True, text=True, timeout=30, check=False,
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr.strip(), "alignment plan invalid")
        self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
