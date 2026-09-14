from __future__ import annotations

import copy
import importlib.util
import json
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

import jsonschema

from tests.test_zcode_migration_proposal import ROOT, proposal

SPEC = importlib.util.spec_from_file_location(
    "migration_rehearsal", ROOT / "tools/rehearse_zcode_migration.py"
)
rehearsal = importlib.util.module_from_spec(SPEC)
assert SPEC.loader
sys.modules[SPEC.name] = rehearsal
SPEC.loader.exec_module(rehearsal)
INPUT = ROOT / "docs/evidence/issue-009/rehearsal-input.json"
RESULT = ROOT / "docs/evidence/issue-009/rehearsal-result.json"


def request_copy(root: Path, mutate=None) -> Path:
    value = json.loads(INPUT.read_text())
    value["run_id"] = str(uuid.uuid4())
    if mutate:
        mutate(value)
    path = root / "input.json"
    path.write_text(json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n")
    return path


class MigrationRehearsalTests(unittest.TestCase):
    def test_real_fixture_run_and_checked_evidence_are_exact(self):
        with tempfile.TemporaryDirectory() as temporary:
            actual = rehearsal.run(ROOT, INPUT, Path(temporary) / "result.json")
        self.assertEqual(actual, proposal.read_json(RESULT))
        self.assertEqual(actual["status"], "passed")
        self.assertEqual(actual["live_rto"], "pending")
        self.assertNotIn("rto_ms", actual)

    def test_twenty_unique_ordered_scenarios_and_expected_fault_flags(self):
        result = proposal.read_json(RESULT)
        self.assertEqual(
            [x["name"] for x in result["scenarios"]], list(rehearsal.SCENARIOS)
        )
        self.assertEqual(len(set(rehearsal.SCENARIOS)), 20)
        self.assertFalse(result["scenarios"][0]["fault_expected"])
        self.assertFalse(result["scenarios"][0]["fault_detected"])
        self.assertTrue(
            all(
                x["fault_expected"] and x["fault_detected"]
                for x in result["scenarios"][1:]
            )
        )
        opened = [x["name"] for x in result["scenarios"] if x["business_opened"]]
        self.assertEqual(opened, ["post_write_rollback_blocked"])

    def test_success_has_forward_machine_nonempty_snapshot_pointer_and_cadence(self):
        item = proposal.read_json(RESULT)["scenarios"][0]
        self.assertEqual(
            [e["state"] for e in item["journal"]],
            ["PREPARED", "DRAINING", "SNAPSHOTTED", "SWITCHED", "CANARY", "COMMITTED"],
        )
        self.assertGreater(item["snapshot"]["asset_count"], 1)
        self.assertRegex(item["snapshot"]["manifest_sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(
            item["pointer_after"]["revision"], item["pointer_before"]["revision"] + 1
        )
        self.assertGreaterEqual(item["cadence"]["successes"], 3)

    def test_input_and_result_closed_schemas_validate(self):
        for path, schema in (
            (INPUT, "zcode-migration-rehearsal-input-v1.json"),
            (RESULT, "zcode-migration-rehearsal-result-v1.json"),
        ):
            jsonschema.Draft202012Validator(
                proposal.read_json(ROOT / "schemas" / schema),
                format_checker=jsonschema.FormatChecker(),
            ).validate(proposal.read_json(path))

    def test_result_replay_rejects_fake_pass_duplicate_reorder_illegal_terminal_seq_and_time(
        self,
    ):
        request = rehearsal.validate_input(proposal.read_json(INPUT))
        base = proposal.read_json(RESULT)
        mutations = []
        mutations.append(
            lambda x: x.update(status="passed", synthetic_transition_ticks=0)
        )
        mutations.append(
            lambda x: x["scenarios"].__setitem__(1, copy.deepcopy(x["scenarios"][0]))
        )
        mutations.append(lambda x: x["scenarios"].reverse())
        mutations.append(lambda x: x["scenarios"][1].update(terminal_state="COMMITTED"))
        mutations.append(lambda x: x["scenarios"][0]["journal"][1].update(seq=1))
        mutations.append(
            lambda x: x["scenarios"][0]["journal"][1].update(
                tick=x["scenarios"][0]["journal"][0]["tick"]
            )
        )
        for mutate in mutations:
            value = copy.deepcopy(base)
            mutate(value)
            with (
                self.subTest(mutate=mutate),
                self.assertRaises(rehearsal.proposal.ProposalError),
            ):
                rehearsal.validate_result(ROOT, request, INPUT, value)

    def test_recomputed_wrong_chain_still_fails_exact_replay(self):
        request = rehearsal.validate_input(proposal.read_json(INPUT))
        value = copy.deepcopy(proposal.read_json(RESULT))
        scenario = value["scenarios"][0]
        scenario["journal"][1]["detail"]["data"] = {"deadline_ticks": 999}
        context = {
            "run_id": request["run_id"],
            "bundle_sha256": request["proposal_bundle_sha256"],
            "site_id": request["synthetic_site"]["site_id"],
            "lease_id": scenario["lease_id"],
        }
        for index, row in enumerate(scenario["journal"]):
            row["prevhash"] = (
                "0" * 64 if index == 0 else scenario["journal"][index - 1]["eventhash"]
            )
            row["eventhash"] = rehearsal._event_hash(
                context,
                row["seq"],
                row["tick"],
                row["state"],
                row["detail"],
                row["prevhash"],
                row["event_kind"],
            )
        with self.assertRaisesRegex(rehearsal.proposal.ProposalError, "replay"):
            rehearsal.validate_result(ROOT, request, INPUT, value)

    def test_no_external_command_network_or_live_adapter_injection(self):
        for key in ("command", "network", "adapter", "output_path"):
            with tempfile.TemporaryDirectory() as temporary:
                path = request_copy(
                    Path(temporary), lambda x, k=key: x.update({k: ["taskkill"]})
                )
                with self.assertRaises(rehearsal.proposal.ProposalError):
                    rehearsal.run(ROOT, path, Path(temporary) / "out.json")
        source = (ROOT / "tools/rehearse_zcode_migration.py").read_text().lower()
        for forbidden in (
            "taskkill",
            "schtasks",
            "socket",
            "requests",
            "urllib",
            "subprocess",
            "patrol",
            "bootstrap",
            "deploy",
        ):
            self.assertNotIn(forbidden, source)


if __name__ == "__main__":
    unittest.main()
