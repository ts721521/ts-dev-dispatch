import importlib.util
import sys
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1] / "src/mb_dispatch_core/identity.py"
SPEC = importlib.util.spec_from_file_location("mb_dispatch_identity", MODULE)
identity = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
sys.modules[SPEC.name] = identity
SPEC.loader.exec_module(identity)

NOW = datetime(2026, 9, 13, 12, 30, tzinfo=timezone.utc)
OBSERVED_AT = "2026-09-13T12:00:00Z"


class SiteIdentityTests(unittest.TestCase):
    def test_http_normalization_has_golden_bytes_and_hash(self):
        implicit = identity.parse_site_identity(
            "HTTPS://Example.COM/Owner/Repo.git", platform="zcode"
        )
        explicit = identity.parse_site_identity(
            "https://example.com:443/Owner/Repo", platform="zcode"
        )
        self.assertEqual(implicit, explicit)
        self.assertEqual(
            implicit.canonical_bytes,
            b'{"host":"example.com","owner":"Owner","port":443,'
            b'"repo":"Repo","scheme":"https"}',
        )
        self.assertEqual(
            implicit.site_key,
            "ead215444d4440380cea55ee76e093e562070c6baf647556dc6a53c9b74f8518",
        )

    def test_idn_ipv4_and_ipv6_hosts_are_normalized(self):
        idn = identity.parse_site_identity("https://例え.テスト/o/r", platform="zcode")
        ipv4 = identity.parse_site_identity("http://127.0.0.1/o/r", platform="zcode")
        ipv6 = identity.parse_site_identity(
            "http://[2001:0DB8:0:0::1]/o/r.git", platform="zcode"
        )
        self.assertEqual(idn.host, "xn--r8jz45g.xn--zckzah")
        self.assertEqual(ipv4.host, "127.0.0.1")
        self.assertEqual(ipv6.host, "2001:db8::1")

    def test_numeric_shorthand_bad_dns_and_unqualified_hosts_are_rejected(self):
        hosts = (
            "127.1",
            "010.000.000.001",
            "999.1.1.1",
            "bad_label.example",
            "-bad.example",
            "bad-.example",
            "xn--.example",
            "intranet",
            "example.com..",
        )
        for host in hosts:
            with self.subTest(host=host), self.assertRaises(identity.IdentityError):
                identity.parse_site_identity(f"https://{host}/o/r", platform="zcode")

    def test_controls_and_ambiguous_paths_are_rejected_without_echo(self):
        inputs = (
            "https://example.com/o/r\nsecret",
            "https://example.com/o/r\x7fsecret",
            "https://example.com//o/r",
            "https://example.com/o//r",
            "https://example.com/o/r/",
            "https://example.com/o/%72",
            "https://example.com/o/..",
        )
        for remote in inputs:
            with (
                self.subTest(remote=remote),
                self.assertRaises(identity.IdentityError) as caught,
            ):
                identity.parse_site_identity(remote, platform="zcode")
            self.assertEqual(str(caught.exception), identity.IDENTITY_ERROR)
            self.assertNotIn("secret", str(caught.exception))

    def test_http_userinfo_and_ssh_password_are_fixed_error(self):
        secret = "do-not-echo-secret"
        inputs = (
            f"https://alice:{secret}@example.com/o/r",
            f"ssh://git:{secret}@example.com/o/r",
        )
        for remote in inputs:
            with (
                self.subTest(remote=remote),
                self.assertRaises(identity.IdentityError) as caught,
            ):
                identity.parse_site_identity(
                    remote,
                    platform="zcode",
                    api_endpoint="https://example.com",
                )
            self.assertEqual(str(caught.exception), identity.IDENTITY_ERROR)
            self.assertNotIn(secret, str(caught.exception))

    def test_ssh_url_and_scp_transport_user_are_discarded(self):
        expected = identity.parse_site_identity(
            "https://example.com/o/r", platform="zcode"
        )
        for remote in (
            "ssh://git@example.com/o/r.git",
            "git@example.com:o/r.git",
        ):
            with self.subTest(remote=remote):
                actual = identity.parse_site_identity(
                    remote,
                    platform="zcode",
                    api_endpoint="https://EXAMPLE.com:443/",
                )
                self.assertEqual(actual, expected)
                alternate = identity.parse_site_identity(
                    remote.replace("git@", "deploy@"),
                    platform="zcode",
                    api_endpoint="https://example.com/",
                )
                self.assertEqual(actual.site_key, alternate.site_key)

    def test_ssh_requires_explicit_same_host_http_api(self):
        with self.assertRaises(identity.IdentityError):
            identity.parse_site_identity("git@example.com:o/r.git", platform="zcode")
        with self.assertRaises(identity.IdentityError):
            identity.parse_site_identity(
                "git@example.com:o/r.git",
                platform="zcode",
                api_endpoint="https://api.example.com/",
            )

    def test_owner_and_credential_username_are_separate(self):
        site = identity.parse_site_identity(
            "https://example.com/repository-owner/repo", platform="zcode"
        )
        query = identity.credential_helper_query(site, "credential-user")
        self.assertEqual(site.owner, "repository-owner")
        self.assertEqual(query["username"], "credential-user")
        self.assertNotIn("credential-user", site.canonical_json)

    def test_consumers_share_key_and_direct_injection_is_rejected(self):
        site = identity.parse_site_identity("https://example.com/o/r", platform="zcode")
        consumers = identity.derive_consumer_namespaces(site, "state-v1")
        self.assertEqual(set(consumers), set(identity.CONSUMERS))
        self.assertEqual(
            {item.site_key for item in consumers.values()}, {site.site_key}
        )
        for item in consumers.values():
            self.assertIn("platform=zcode/schema=state-v1/site=", item.key)
        invalid = (
            ("other", "zcode", "state-v1", site.site_key),
            ("hud", "codex", "state-v1", site.site_key),
            ("hud", "zcode", "../state", site.site_key),
            ("hud", "zcode", "state-v1", site.site_key.upper()),
            ("hud", "zcode", "state-v1", "0" * 63),
        )
        for values in invalid:
            with self.subTest(values=values), self.assertRaises(identity.IdentityError):
                identity.ConsumerNamespace(*values)

    def test_codex_and_bad_general_inputs_are_rejected(self):
        for remote, platform in (
            ("https://example.com/o/r", "codex"),
            ("https://example.com/o", "zcode"),
            ("https://example.com:99999/o/r", "zcode"),
            ("https://example.com:/o/r", "zcode"),
            ("https://[2001:db8::1]:/o/r", "zcode"),
            ("ftp://example.com/o/r", "zcode"),
            ("https://example.com/o/r?token=secret", "zcode"),
        ):
            with self.subTest(remote=remote), self.assertRaises(identity.IdentityError):
                identity.parse_site_identity(remote, platform=platform)

    def test_api_endpoint_rejects_empty_port_and_multiple_root_dots(self):
        for endpoint in (
            "https://example.com:",
            "https://[2001:db8::1]:",
            "https://example.com../",
        ):
            with (
                self.subTest(endpoint=endpoint),
                self.assertRaises(identity.IdentityError),
            ):
                identity.parse_site_identity(
                    "git@example.com:o/r.git",
                    platform="zcode",
                    api_endpoint=endpoint,
                )


class CapabilityTests(unittest.TestCase):
    def evidence(
        self,
        capability,
        *,
        operating_system="windows",
        basis="behavior",
        kind="runtime_probe",
        observed_at=OBSERVED_AT,
        source="evidence/offline-probe.json",
        observation=None,
    ):
        return identity.CapabilityEvidence.from_observation(
            capability=capability,
            operating_system=operating_system,
            basis=basis,
            kind=kind,
            observation={"supported": True} if observation is None else observation,
            observed_at=observed_at,
            source=source,
        )

    def checks(self, operating_system="windows", status="verified"):
        return {
            name: identity.CapabilityCheck(
                status=status,
                evidence=(
                    self.evidence(name, operating_system=operating_system)
                    if status == "verified"
                    else None
                ),
            )
            for name in identity.OS_REQUIRED_CAPABILITIES[operating_system]
        }

    def test_verified_windows_and_macos_matrices_use_independent_required_sets(self):
        windows = identity.require_capabilities("windows", self.checks(), now=NOW)
        macos = identity.require_capabilities("macos", self.checks("macos"), now=NOW)
        self.assertIn("windows_atomic_pointer_replace", windows.checks)
        self.assertNotIn("posix_atomic_pointer_replace", windows.checks)
        self.assertIn("posix_atomic_pointer_replace", macos.checks)
        self.assertNotIn("windows_atomic_pointer_replace", macos.checks)
        with self.assertRaises(identity.CapabilityError):
            self.evidence("windows_atomic_pointer_replace", operating_system="macos")

    def test_evidence_hash_binds_metadata_and_observation(self):
        first = self.evidence("app_server")
        second = self.evidence("config_schema")
        changed = self.evidence("app_server", observation={"supported": False})
        self.assertNotEqual(first.value_hash, second.value_hash)
        self.assertNotEqual(first.value_hash, changed.value_hash)
        self.assertFalse(hasattr(first, "observation"))
        with self.assertRaises(identity.CapabilityError):
            replace(first, source="other.json")

    def test_matrix_matches_each_key_capability_platform_and_os(self):
        checks = self.checks()
        checks["app_server"] = identity.CapabilityCheck(
            "verified", self.evidence("config_schema")
        )
        with self.assertRaises(identity.CapabilityError):
            identity.capability_matrix("windows", checks)

        mac_evidence = self.evidence("app_server", operating_system="macos")
        checks = self.checks()
        checks["app_server"] = identity.CapabilityCheck("verified", mac_evidence)
        with self.assertRaises(identity.CapabilityError):
            identity.capability_matrix("windows", checks)

        with self.assertRaises(identity.CapabilityError):
            replace(mac_evidence, platform="codex")

    def test_unknown_and_unsupported_required_checks_fail_closed(self):
        for status in ("unknown", "unsupported"):
            checks = self.checks()
            checks["app_server"] = identity.CapabilityCheck(status)
            with (
                self.subTest(status=status),
                self.assertRaises(identity.CapabilityError),
            ):
                identity.require_capabilities("windows", checks, now=NOW)

    def test_version_and_build_info_basis_cannot_verify_under_renamed_kind(self):
        for basis in ("version", "build_info"):
            evidence = self.evidence("app_server", basis=basis, kind="runtime_probe")
            with self.subTest(basis=basis), self.assertRaises(identity.CapabilityError):
                identity.CapabilityCheck("verified", evidence)

    def test_strict_json_observation_and_golden_hashes(self):
        evidence = self.evidence(
            "app_server",
            observation={"a": [True, None, "x"], "n": 7},
        )
        self.assertEqual(
            evidence.observation_hash,
            "cb33f71b29df51ead885f971f156d0e873e1659d7b04b85cdadbd1dbcf03e78a",
        )
        self.assertEqual(
            evidence.value_hash,
            "abac74247dc0341d00f932830fe7082dd69c0ed8da5a40bb8490648dc09c48ee",
        )
        invalid = (
            1.0,
            ("tuple",),
            {1: "non-string-key"},
            identity.MAX_SAFE_INTEGER + 1,
            "\ud800",
        )
        for observation in invalid:
            with (
                self.subTest(observation=repr(observation)),
                self.assertRaises(identity.CapabilityError),
            ):
                self.evidence("app_server", observation=observation)

    def test_strict_json_rejects_cycles_and_excessive_depth_with_fixed_error(self):
        cyclic = []
        cyclic.append(cyclic)
        deep = None
        for _ in range(identity.MAX_JSON_DEPTH + 1):
            deep = [deep]
        for observation in (cyclic, deep):
            with self.assertRaises(identity.CapabilityError) as caught:
                self.evidence("app_server", observation=observation)
            self.assertEqual(str(caught.exception), identity.CAPABILITY_ERROR)

    def test_rfc3339_utc_normalization_future_and_stale_rejection(self):
        normalized = self.evidence(
            "app_server", observed_at="2026-09-13T12:00:00+00:00"
        )
        self.assertEqual(normalized.observed_at, OBSERVED_AT)
        for observed_at in (
            "2026-09-13 12:00:00Z",
            "2026-09-13T12:00:00+08:00",
            "2026-09-13T12:00:00z",
        ):
            with (
                self.subTest(observed_at=observed_at),
                self.assertRaises(identity.CapabilityError),
            ):
                self.evidence("app_server", observed_at=observed_at)

        for observed_at in ("2026-09-13T12:36:00Z", "2026-08-01T00:00:00Z"):
            checks = self.checks()
            checks["app_server"] = identity.CapabilityCheck(
                "verified", self.evidence("app_server", observed_at=observed_at)
            )
            with (
                self.subTest(observed_at=observed_at),
                self.assertRaises(identity.CapabilityError),
            ):
                identity.require_capabilities(
                    "windows", checks, now=NOW, max_age=timedelta(days=30)
                )

    def test_source_must_be_safe_relative_posix_identifier(self):
        for source in (
            "C:/evidence.json",
            "C:\\evidence.json",
            "/evidence.json",
            "../evidence.json",
            "evidence/../probe.json",
            "evidence//probe.json",
            "https://user:secret@example.com/probe",
        ):
            with (
                self.subTest(source=source),
                self.assertRaises(identity.CapabilityError),
            ):
                self.evidence("app_server", source=source)

    def test_invalid_status_matrix_shape_and_error_are_fixed(self):
        for status in (None, "yes", 1):
            with (
                self.subTest(status=status),
                self.assertRaises(identity.CapabilityError) as caught,
            ):
                identity.CapabilityCheck(status)
            self.assertEqual(str(caught.exception), identity.CAPABILITY_ERROR)
        omitted = self.checks()
        omitted.pop("app_server")
        extra = self.checks()
        extra["invented"] = identity.CapabilityCheck("unknown")
        for checks in (omitted, extra):
            with self.assertRaises(identity.CapabilityError):
                identity.capability_matrix("windows", checks)


if __name__ == "__main__":
    unittest.main()
