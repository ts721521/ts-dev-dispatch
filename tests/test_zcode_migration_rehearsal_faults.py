from __future__ import annotations

import copy
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.test_zcode_migration_rehearsal import (
    INPUT,
    RESULT,
    ROOT,
    proposal,
    rehearsal,
    request_copy,
)


class MigrationRehearsalFaultTests(unittest.TestCase):
    def test_fixture_outcomes_cover_all_failure_domains(self):
        result = proposal.read_json(RESULT)
        terminals = {x["name"]: x["terminal_state"] for x in result["scenarios"]}
        for name in (
            "lease_conflict",
            "lease_loss",
            "drain_timeout",
            "writer_reappears",
            "direct_resume_active",
            "cas_conflict",
            "pointer_third_value",
            "task_identity_mismatch",
            "crash_after_switch",
            "canary_failure",
            "canary_timeout",
            "quiet_period_reset",
        ):
            self.assertEqual(terminals[name], "ROLLED_BACK")
        for name in (
            "snapshot_partial",
            "incompatible_snapshot",
            "snapshot_credentials",
            "post_write_rollback_blocked",
            "evidence_tamper",
            "isolation_escape",
        ):
            self.assertEqual(terminals[name], "ROLLBACK_BLOCKED")
        self.assertEqual(terminals["business_open_rejected"], "ROLLED_BACK")

    def test_traversal_symlink_and_reparse_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            with self.assertRaises(rehearsal.proposal.ProposalError):
                rehearsal._contained(root, "../escape")
            target = root / "target"
            target.write_text("x")
            link = root / "link"
            try:
                link.symlink_to(target)
            except OSError:
                pass
            else:
                with self.assertRaises(rehearsal.proposal.ProposalError):
                    rehearsal._contained(root, "link", existing=True)
            fake = mock.Mock()
            fake.st_file_attributes = rehearsal.REPARSE_POINT
            fake.st_mode = stat.S_IFDIR
            existing = root / "junction"
            existing.mkdir()
            with (
                mock.patch.object(Path, "lstat", return_value=fake),
                self.assertRaises(rehearsal.proposal.ProposalError),
            ):
                rehearsal._contained(root, "junction", existing=True)

    def test_partial_missing_symlink_incompatible_credential_and_corrupt_snapshots_fail(
        self,
    ):
        request = rehearsal.validate_input(proposal.read_json(INPUT))
        for fault in (
            "partial",
            "missing",
            "symlink",
            "incompatible",
            "credentials",
            "corrupt",
        ):
            with (
                self.subTest(fault=fault),
                tempfile.TemporaryDirectory() as temporary,
                self.assertRaises(rehearsal.proposal.ProposalError),
            ):
                rehearsal._make_snapshot(Path(temporary), request, fault)

    def test_cadence_threshold_deadline_business_open_and_post_write_are_enforced(self):
        result = {x["name"]: x for x in proposal.read_json(RESULT)["scenarios"]}
        self.assertEqual(result["canary_timeout"]["cadence"]["successes"], 0)
        self.assertEqual(result["canary_timeout"]["rollback_result"], "restored")
        self.assertFalse(result["business_open_rejected"]["business_opened"])
        rejected = result["business_open_rejected"]
        self.assertEqual(rejected["rollback_result"], "restored")
        self.assertEqual(rejected["pointer_after"], rejected["pointer_before"])
        decision = [x for x in rejected["journal"] if x["event_kind"] == "decision"]
        self.assertEqual(
            [x["detail"]["code"] for x in decision], ["business_open_rejected"]
        )
        self.assertEqual(
            result["post_write_rollback_blocked"]["rollback_result"], "blocked"
        )
        post_write = result["post_write_rollback_blocked"]
        self.assertTrue(post_write["business_opened"])
        self.assertEqual(
            [
                x["detail"]["code"]
                for x in post_write["journal"]
                if x["event_kind"] == "decision"
            ],
            ["first_business_write"],
        )

    def test_unknown_empty_duplicate_and_malformed_input_fail_before_output(self):
        mutations = (
            lambda x: x.update(unknown=True),
            lambda x: x["migration"].update(workers=[]),
            lambda x: x["scenarios"].__setitem__(1, copy.deepcopy(x["scenarios"][0])),
            lambda x: x["fake_timing"].update(cadence_ticks=0),
            lambda x: x["pointer"].update(raw_sha256="0" * 64),
            lambda x: x["snapshot"].update(assets=[]),
        )
        for mutate in mutations:
            with (
                self.subTest(mutate=mutate),
                tempfile.TemporaryDirectory() as temporary,
            ):
                root = Path(temporary)
                path = request_copy(root, mutate)
                output = root / "out.json"
                with self.assertRaises(rehearsal.proposal.ProposalError):
                    rehearsal.run(ROOT, path, output)
                self.assertFalse(output.exists())

    def test_existing_output_never_overwritten(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "result.json"
            output.write_text("sentinel")
            with self.assertRaises(FileExistsError):
                rehearsal.run(ROOT, INPUT, output)
            self.assertEqual(output.read_text(), "sentinel")

    def test_output_requires_existing_private_temp_or_fixed_evidence_parent(self):
        outside = ROOT / "issue-009-forbidden-result.json"
        with self.assertRaises(rehearsal.proposal.ProposalError):
            rehearsal.run(ROOT, INPUT, outside)
        self.assertFalse(outside.exists())
        with tempfile.TemporaryDirectory() as temporary:
            missing = Path(temporary) / "missing" / "result.json"
            with self.assertRaises(rehearsal.proposal.ProposalError):
                rehearsal.run(ROOT, INPUT, missing)
            self.assertFalse(missing.exists())

    def test_snapshot_paths_reject_reserved_non_nfc_and_casefold_collisions(self):
        request = proposal.read_json(INPUT)
        mutations = (
            lambda x: x["snapshot"]["assets"][0].update(path="CON.txt"),
            lambda x: x["snapshot"]["assets"][0].update(path="e\u0301.txt"),
            lambda x: x["snapshot"]["assets"][1].update(
                path=x["snapshot"]["assets"][0]["path"].upper()
            ),
            lambda x: x["snapshot"]["assets"][0].update(path="../source.txt"),
            lambda x: x["snapshot"]["assets"][0].update(path="manifest.json"),
            lambda x: x["snapshot"]["assets"][0].update(path="MANIFEST.JSON"),
            lambda x: x["snapshot"]["assets"][0].update(path="nested/../manifest.json"),
        )
        for mutate in mutations:
            value = copy.deepcopy(request)
            mutate(value)
            with self.assertRaises(rehearsal.proposal.ProposalError):
                rehearsal.validate_input(value)

    def test_manifest_records_are_reread_as_exact_hash_size_category_mappings(self):
        request = rehearsal.validate_input(proposal.read_json(INPUT))
        real_read = rehearsal.proposal.read_json

        def tamper_manifest(path):
            value = real_read(path)
            if Path(path).name.casefold() == "manifest.json":
                value["assets"][0]["category"] = "router"
            return value

        with (
            tempfile.TemporaryDirectory() as temporary,
            mock.patch.object(
                rehearsal.proposal, "read_json", side_effect=tamper_manifest
            ),
            self.assertRaises(rehearsal.proposal.ProposalError),
        ):
            rehearsal._make_snapshot(Path(temporary), request, "none")

    def test_full_run_and_result_validation_reject_rebound_fixture_identity(self):
        mutations = (
            lambda x: x.update(base_commit="f" * 40),
            lambda x: [
                x["releases"]["new"][variant].update(release_id="forged-release")
                for variant in ("native", "generic")
            ],
            lambda x: (
                x["releases"].update(
                    old={
                        **x["releases"]["old"],
                        "release_id": "forged-old-release",
                    }
                ),
                x.update(pointer=rehearsal._pointer_record("forged-old-release", 8)),
            ),
            lambda x: x["snapshot"]["assets"][0].update(content="Bearer forged-value"),
        )
        result = proposal.read_json(RESULT)
        for mutate in mutations:
            with (
                self.subTest(mutate=mutate),
                tempfile.TemporaryDirectory() as temporary,
            ):
                root = Path(temporary)
                raw = proposal.read_json(INPUT)
                mutate(raw)
                path = root / "input.json"
                path.write_bytes(proposal.canonical_bytes(raw))
                with self.assertRaises(rehearsal.proposal.ProposalError):
                    rehearsal.run(ROOT, path, root / "out.json")
                with self.assertRaises(rehearsal.proposal.ProposalError):
                    rehearsal.validate_result(ROOT, raw, path, result)

    def test_artifact_replay_rejects_rehashed_forged_input_packages(self):
        with tempfile.TemporaryDirectory() as temporary:
            copy_root = Path(temporary) / "repo"
            subprocess.run(
                ["git", "clone", "-q", "--no-hardlinks", str(ROOT), str(copy_root)],
                check=True,
            )
            for relative in (
                *rehearsal.ARTIFACT_PATHS,
                "docs/evidence/issue-009/rehearsal-artifacts.json",
            ):
                source = ROOT / relative
                target = copy_root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
            input_path = copy_root / "docs/evidence/issue-009/rehearsal-input.json"
            index_path = copy_root / "docs/evidence/issue-009/rehearsal-artifacts.json"
            base_input = proposal.read_json(input_path)
            base_index = proposal.read_json(index_path)
            key = "docs/evidence/issue-009/rehearsal-input.json"
            mutations = (
                lambda x: x.update(base_commit="f" * 40),
                lambda x: [
                    x["releases"]["new"][variant].update(release_id="forged-release")
                    for variant in ("native", "generic")
                ],
                lambda x: (
                    x["releases"].update(
                        old={
                            **x["releases"]["old"],
                            "release_id": "forged-old-release",
                        }
                    ),
                    x.update(
                        pointer=rehearsal._pointer_record("forged-old-release", 8)
                    ),
                ),
                lambda x: x["snapshot"]["assets"][0].update(
                    content="Bearer forged-value"
                ),
            )
            for mutate in mutations:
                value = copy.deepcopy(base_input)
                index = copy.deepcopy(base_index)
                mutate(value)
                input_path.write_bytes(proposal.canonical_bytes(value))
                digest = proposal.file_sha(input_path)
                index["artifacts"][key] = {
                    "sha256": digest,
                    "size": input_path.stat().st_size,
                }
                index["bindings"]["input_sha256"] = digest
                index_path.write_bytes(proposal.canonical_bytes(index))
                with (
                    self.subTest(mutate=mutate),
                    self.assertRaises(rehearsal.proposal.ProposalError),
                ):
                    rehearsal.validate_artifacts(
                        copy_root, index_path, proposal.file_sha(index_path)
                    )

    def test_raw_hash_cas_conflict_is_an_actual_override_driven_rollback(self):
        request = rehearsal.validate_input(proposal.read_json(INPUT))
        fixture = copy.deepcopy(request["scenarios"][9])
        fixture["override"]["pointer_fault"] = "raw_hash"
        with tempfile.TemporaryDirectory() as temporary:
            result = rehearsal._run_scenario(request, fixture, 9, Path(temporary))
        self.assertEqual(result["terminal_state"], "ROLLED_BACK")
        self.assertEqual(result["journal"][-1]["detail"]["code"], "pointer_conflict")

    def test_task_action_and_trigger_identity_faults_are_detected(self):
        request = rehearsal.validate_input(proposal.read_json(INPUT))
        for fault in ("actions", "triggers"):
            fixture = copy.deepcopy(request["scenarios"][11])
            fixture["override"]["task_fault"] = fault
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as temporary:
                result = rehearsal._run_scenario(request, fixture, 11, Path(temporary))
                self.assertEqual(result["terminal_state"], "ROLLED_BACK")
                self.assertEqual(
                    result["journal"][-1]["detail"]["code"],
                    "task_identity_mismatch",
                )

    def test_terminal_append_and_invalid_transition_are_impossible(self):
        request = rehearsal.validate_input(proposal.read_json(INPUT))
        item = proposal.read_json(RESULT)["scenarios"][0]
        context = {
            "run_id": request["run_id"],
            "bundle_sha256": request["proposal_bundle_sha256"],
            "site_id": request["synthetic_site"]["site_id"],
            "lease_id": item["lease_id"],
        }
        forged = copy.deepcopy(item["journal"])
        forged.append(copy.deepcopy(forged[-1]))
        forged[-1]["seq"] += 1
        forged[-1]["tick"] += 1
        self.assertFalse(rehearsal._chain_valid(forged, context))

    def test_result_binds_tools_input_bundle_and_all_commits(self):
        result = proposal.read_json(RESULT)
        self.assertEqual(
            result["bindings"],
            rehearsal._bindings(ROOT, proposal.read_json(INPUT), INPUT),
        )
        self.assertEqual(result["bindings"]["input_sha256"], proposal.file_sha(INPUT))

    def test_all_synthetic_ticks_are_accounted_without_a_live_rto(self):
        result = proposal.read_json(RESULT)
        self.assertEqual(
            result["synthetic_transition_ticks"],
            sum(x["cadence"]["transition_ticks"] for x in result["scenarios"]),
        )
        self.assertEqual(result["live_rto"], "pending")

    def test_artifact_replay_rejects_deletion_result_replacement_and_index_replacement(
        self,
    ):
        index = ROOT / "docs/evidence/issue-009/rehearsal-artifacts.json"
        digest = proposal.file_sha(index)
        self.assertEqual(
            rehearsal.validate_artifacts(ROOT, index, digest)["live_calls"], 0
        )
        with tempfile.TemporaryDirectory() as temporary:
            forged = Path(temporary) / "index.json"
            value = proposal.read_json(index)
            value["artifacts"].pop(next(iter(value["artifacts"])))
            forged.write_bytes(proposal.canonical_bytes(value))
            with self.assertRaises(rehearsal.proposal.ProposalError):
                rehearsal.validate_artifacts(ROOT, forged, proposal.file_sha(forged))
            replaced = Path(temporary) / "result.json"
            replaced.write_text('{"status":"passed"}')
            value = proposal.read_json(index)
            value["bindings"]["result_path"] = str(replaced).replace("\\", "/")
            forged.write_bytes(proposal.canonical_bytes(value))
            with self.assertRaises(rehearsal.proposal.ProposalError):
                rehearsal.validate_artifacts(ROOT, forged, proposal.file_sha(forged))


if __name__ == "__main__":
    unittest.main()
