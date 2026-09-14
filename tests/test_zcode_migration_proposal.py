from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import jsonschema

ROOT = Path(__file__).parents[1]
SPEC = importlib.util.spec_from_file_location(
    "migration_proposal", ROOT / "tools/validate_zcode_migration_proposal.py"
)
proposal = importlib.util.module_from_spec(SPEC)
assert SPEC.loader
sys.modules[SPEC.name] = proposal
SPEC.loader.exec_module(proposal)
PLAN = proposal.PLAN_ROOT


def clone_with_untracked() -> tuple[tempfile.TemporaryDirectory, Path]:
    temporary = tempfile.TemporaryDirectory()
    copy = Path(temporary.name) / "repo"
    subprocess.run(
        ["git", "clone", "-q", "--no-hardlinks", str(ROOT), str(copy)], check=True
    )
    shutil.copytree(ROOT / PLAN, copy / PLAN, dirs_exist_ok=True)
    shutil.copytree(ROOT / "schemas", copy / "schemas", dirs_exist_ok=True)
    return temporary, copy


def dump(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n")


class MigrationProposalTests(unittest.TestCase):
    def test_exact_proposal_validates_and_all_live_boundaries_are_closed(self):
        self.assertEqual(proposal.validate(ROOT)["status"], "valid")
        for name in (
            "promotion-plan.json",
            "rollback-plan.json",
            "proposal-bundle.json",
        ):
            value = proposal.read_json(ROOT / PLAN / name)
            self.assertFalse(value["execution_allowed"])
            self.assertFalse(value["promotion_allowed"])
            self.assertEqual(value["release_acceptance"], "blocked")
            self.assertIsNone(value["authorization_receipt"])

    def test_three_plans_validate_against_exact_closed_schemas(self):
        for instance, schema in (
            ("promotion-plan.json", "zcode-promotion-plan-v1.json"),
            ("rollback-plan.json", "zcode-rollback-plan-v1.json"),
            ("proposal-bundle.json", "zcode-migration-proposal-bundle-v1.json"),
        ):
            jsonschema.Draft202012Validator(
                proposal.read_json(ROOT / "schemas" / schema)
            ).validate(proposal.read_json(ROOT / PLAN / instance))

    def test_dangerous_boolean_with_all_downstream_hashes_recomputed_is_rejected(self):
        temporary, copy = clone_with_untracked()
        with temporary:
            promotion = json.loads((copy / PLAN / "promotion-plan.json").read_text())
            promotion["drain"]["freeze_dispatch"] = False
            dump(copy / PLAN / "promotion-plan.json", promotion)
            rollback = json.loads((copy / PLAN / "rollback-plan.json").read_text())
            rollback["promotion_plan_sha256"] = proposal.file_sha(
                copy / PLAN / "promotion-plan.json"
            )
            dump(copy / PLAN / "rollback-plan.json", rollback)
            bundle = json.loads((copy / PLAN / "proposal-bundle.json").read_text())
            bundle["plans"] = {
                "promotion_sha256": proposal.file_sha(
                    copy / PLAN / "promotion-plan.json"
                ),
                "rollback_sha256": proposal.file_sha(
                    copy / PLAN / "rollback-plan.json"
                ),
            }
            dump(copy / PLAN / "proposal-bundle.json", bundle)
            with self.assertRaises(proposal.ProposalError):
                proposal.validate(copy)

    def test_pid_process_enumeration_cannot_satisfy_drain_proof(self):
        mutations = (
            lambda drain: drain.update(pid_process_enumeration_sufficient=True),
            lambda drain: drain.update(pid_process_enumeration_role=["pid", "process"]),
            lambda drain: drain.update(
                legacy_writer_direct_resume_proof_required=False
            ),
        )
        for mutate in mutations:
            temporary, copy = clone_with_untracked()
            with self.subTest(mutate=mutate), temporary:
                promotion = json.loads(
                    (copy / PLAN / "promotion-plan.json").read_text()
                )
                mutate(promotion["drain"])
                dump(copy / PLAN / "promotion-plan.json", promotion)
                rollback = json.loads(
                    (copy / PLAN / "rollback-plan.json").read_text()
                )
                rollback["promotion_plan_sha256"] = proposal.file_sha(
                    copy / PLAN / "promotion-plan.json"
                )
                dump(copy / PLAN / "rollback-plan.json", rollback)
                bundle = json.loads(
                    (copy / PLAN / "proposal-bundle.json").read_text()
                )
                bundle["plans"] = {
                    "promotion_sha256": proposal.file_sha(
                        copy / PLAN / "promotion-plan.json"
                    ),
                    "rollback_sha256": proposal.file_sha(
                        copy / PLAN / "rollback-plan.json"
                    ),
                }
                dump(copy / PLAN / "proposal-bundle.json", bundle)
                with self.assertRaises(proposal.ProposalError):
                    proposal.validate(copy)

    def test_empty_backup_or_live_requirements_rejected_even_when_hashes_recomputed(
        self,
    ):
        for field in ("backup_inventory", "live_requirements"):
            temporary, copy = clone_with_untracked()
            with temporary:
                promotion = json.loads(
                    (copy / PLAN / "promotion-plan.json").read_text()
                )
                promotion[field] = []
                dump(copy / PLAN / "promotion-plan.json", promotion)
                rollback = json.loads((copy / PLAN / "rollback-plan.json").read_text())
                rollback["promotion_plan_sha256"] = proposal.file_sha(
                    copy / PLAN / "promotion-plan.json"
                )
                dump(copy / PLAN / "rollback-plan.json", rollback)
                bundle = json.loads((copy / PLAN / "proposal-bundle.json").read_text())
                bundle["plans"] = {
                    "promotion_sha256": proposal.file_sha(
                        copy / PLAN / "promotion-plan.json"
                    ),
                    "rollback_sha256": proposal.file_sha(
                        copy / PLAN / "rollback-plan.json"
                    ),
                }
                dump(copy / PLAN / "proposal-bundle.json", bundle)
                with self.assertRaises(proposal.ProposalError):
                    proposal.validate(copy)

    def test_git_blob_bindings_are_commit_specific_and_lf_stable(self):
        issue = proposal.read_json(ROOT / PLAN / "proposal-bundle.json")["issue_008"]
        self.assertEqual(
            issue["result_sha256"],
            proposal.sha256(
                proposal._git_blob(ROOT, issue["subject_commit"], issue["result_path"])
            ),
        )
        self.assertEqual(
            issue["final_review_sha256"],
            proposal.sha256(
                proposal._git_blob(
                    ROOT, issue["review_commit"], issue["final_review_path"]
                )
            ),
        )
        committed = proposal._git_blob(
            ROOT, issue["review_commit"], issue["final_review_path"]
        )
        working = (ROOT / issue["final_review_path"]).read_bytes()
        self.assertEqual(committed, working.replace(b"\r\n", b"\n"))

    def test_validation_uses_exactly_two_fixed_git_shows_and_one_ancestry_check(self):
        issue = proposal.read_json(ROOT / PLAN / "proposal-bundle.json")["issue_008"]
        real_run = subprocess.run
        with mock.patch.object(proposal.subprocess, "run", wraps=real_run) as run_spy:
            proposal.validate(ROOT)
        self.assertEqual(
            [call.args[0] for call in run_spy.call_args_list],
            [
                ["git", "show", f"{issue['subject_commit']}:{issue['result_path']}"],
                [
                    "git",
                    "show",
                    f"{issue['review_commit']}:{issue['final_review_path']}",
                ],
                [
                    "git",
                    "merge-base",
                    "--is-ancestor",
                    issue["subject_commit"],
                    issue["review_commit"],
                ],
            ],
        )
        for call in run_spy.call_args_list:
            self.assertEqual(call.kwargs["cwd"], ROOT.resolve())
            self.assertTrue(call.kwargs["capture_output"])
            self.assertFalse(call.kwargs["check"])
            self.assertFalse(call.kwargs["shell"])

    def test_strict_ijson_and_sensitive_content_rejection(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for index, raw in enumerate(
                (
                    b'{"x":1,"x":2}',
                    b'{"x":1.5}',
                    b'{"x":9007199254740992}',
                    b'{"x":NaN}',
                )
            ):
                path = root / f"bad-{index}.json"
                path.write_bytes(raw)
                with self.assertRaises(proposal.ProposalError):
                    proposal.read_json(path)
        for value in (
            "\ud800",
            "e\u0301",
            {"api_token": "x"},
            {"content": "password=oops"},
            {"path": "C:/live"},
            {"api_key": "x"},
            {"access_key": "x"},
            {"authorization": "x"},
            {"bearer": "x"},
            {"cookie": "x"},
            {"session": "x"},
            {"content": "-----BEGIN PRIVATE KEY-----"},
            {"content": "ghp_abcdefghijklmnopqrstuvwxyz"},
            {"content": "glpat-abcdefghijklmnopqrstuvwxyz"},
            {"content": "AKIAABCDEFGHIJKLMNOP"},
            {"content": "Bearer opaque-value"},
        ):
            with self.assertRaises(proposal.ProposalError):
                proposal._reject_sensitive(proposal._ijson(value))

    def test_plan_relations_are_one_way_and_rollback_claims_are_exact(self):
        promotion = proposal.read_json(ROOT / PLAN / "promotion-plan.json")
        rollback = proposal.read_json(ROOT / PLAN / "rollback-plan.json")
        self.assertNotIn("rollback_plan_sha256", json.dumps(promotion))
        self.assertEqual(
            rollback["promotion_plan_sha256"],
            proposal.file_sha(ROOT / PLAN / "promotion-plan.json"),
        )
        self.assertEqual(
            rollback["rto"], "live_RTO_pending_measured_authorized_rehearsal"
        )
        self.assertEqual(
            rollback["terminal_states"], ["ROLLED_BACK", "ROLLBACK_BLOCKED"]
        )


if __name__ == "__main__":
    unittest.main()
