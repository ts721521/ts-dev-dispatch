#!/usr/bin/env python3
"""Explicit, ZCode-only immutable install and pointer lifecycle helpers.

The module never discovers or mutates a live installation implicitly. Callers must
provide an isolated root, an authenticated archive digest, and ``execute=True``.
Task/process behavior is represented by optional injected hooks so tests and a
future authorized operator can bind exact task identities without hidden effects.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mb_dispatch_core import activation, identity, packaging

try:
    from tools.observe_zcode_resolver import (
        DEFAULT_CODEX_SHARED_ROOT,
        validate_zcode_isolation,
    )
except ModuleNotFoundError:  # Direct ``python tools/zcode_deploy.py`` execution.
    from observe_zcode_resolver import (  # type: ignore[no-redef]
        DEFAULT_CODEX_SHARED_ROOT,
        validate_zcode_isolation,
    )


class DeploymentError(RuntimeError):
    pass


ABSENT_POINTER_SHA256 = hashlib.sha256(b"").hexdigest()


def _canonical(value: object) -> bytes:
    return (
        json.dumps(
            value, ensure_ascii=True, sort_keys=True, separators=(",", ":")
        ).encode("ascii")
        + b"\n"
    )


def _write_exclusive(path: Path, raw: bytes) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    descriptor = os.open(path, flags, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())


def _access_path(path: Path) -> Path:
    """Use a Win32 extended path only after local absolute-path validation."""

    if os.name != "nt":
        return path
    raw = str(path)
    if (
        not path.is_absolute()
        or len(path.drive) != 2
        or path.drive[1] != ":"
        or raw.startswith(("\\\\", "//", "\\\\?\\", "\\\\.\\"))
        or ".." in path.parts
    ):
        raise DeploymentError("nonlocal deployment path rejected")
    return Path("\\\\?\\" + os.path.normpath(raw))


def _read_bytes(path: Path) -> bytes:
    return _access_path(path).read_bytes()


def _inventory_directory(path: Path) -> dict[str, dict[str, Any]]:
    try:
        info = path.lstat()
        if packaging._is_link_or_reparse(info):
            raise DeploymentError("deployment directory link rejected")
        return packaging._inventory_destination(_access_path(path))
    except (OSError, RuntimeError, ValueError, packaging.PackagingError) as exc:
        if isinstance(exc, DeploymentError):
            raise
        raise DeploymentError("deployment inventory failed") from exc


@dataclass(frozen=True, slots=True)
class InstalledRelease:
    release_id: str
    tree_sha256: str
    variant: str
    directory: Path


@dataclass(frozen=True, slots=True)
class NativeSkillMutation:
    resolved_root: Path
    staging_root: Path | None
    prior_root: Path
    prior_absent: Path


@dataclass(frozen=True, slots=True)
class TaskMutationProtocol:
    snapshot: Callable[[object], object]
    apply: Callable[[object, int], object]
    restore: Callable[[object, object], object]


def _task_protocol(value: TaskMutationProtocol | None) -> TaskMutationProtocol | None:
    if value is None:
        return None
    if not isinstance(value, TaskMutationProtocol) or not all(
        callable(item) for item in (value.snapshot, value.apply, value.restore)
    ):
        raise DeploymentError("task mutation protocol invalid")
    return value


def windows_scheduled_task_protocol(
    runner: Callable[..., object],
) -> TaskMutationProtocol:
    """Bind explicit Windows task snapshot/apply/restore operations."""

    if os.name != "nt" or not callable(runner):
        raise DeploymentError("Windows task protocol unavailable")

    def task_fields(task_identity: object) -> tuple[str, str, int]:
        if not isinstance(task_identity, Mapping):
            raise DeploymentError("task identity invalid")
        name = task_identity.get("name")
        desired_xml = task_identity.get("desired_xml")
        command_path = task_identity.get("command_path")
        command_sha256 = task_identity.get("command_sha256")
        runner_path = task_identity.get("runner_path")
        runner_sha256 = task_identity.get("runner_sha256")
        state_root = task_identity.get("state_root")
        site_url = task_identity.get("site_url")
        release_id = task_identity.get("release_id")
        revision = task_identity.get("revision")
        runtime_hashes = {
            name: task_identity.get(name)
            for name in (
                "config_sha256",
                "pointer_sha256",
                "task_sha256",
                "source_sha256",
            )
        }
        if (
            not isinstance(name, str)
            or not name
            or not isinstance(desired_xml, str)
            or not desired_xml
            or not isinstance(command_path, str)
            or not Path(command_path).is_absolute()
            or Path(command_path).name.casefold() != "pwsh.exe"
            or not isinstance(command_sha256, str)
            or not isinstance(runner_path, str)
            or not Path(runner_path).is_absolute()
            or not isinstance(runner_sha256, str)
            or len(runner_sha256) != 64
            or any(char not in "0123456789abcdef" for char in runner_sha256)
            or not isinstance(state_root, str)
            or not Path(state_root).is_absolute()
            or not isinstance(site_url, str)
            or identity.parse_site_identity(site_url, platform="zcode").site_key == ""
            or not isinstance(release_id, str)
            or not release_id
            or type(revision) is not int
            or revision < 0
        ):
            raise DeploymentError("task identity invalid")
        try:
            command_raw = Path(command_path).read_bytes()
            runner_raw = Path(runner_path).read_bytes()
        except OSError as exc:
            raise DeploymentError("task runner unavailable") from exc
        if (
            hashlib.sha256(command_raw).hexdigest() != command_sha256
            or hashlib.sha256(runner_raw).hexdigest() != runner_sha256
            or any(
                not isinstance(value, str)
                or len(value) != 64
                or any(char not in "0123456789abcdef" for char in value)
                for value in (command_sha256, *runtime_hashes.values())
            )
        ):
            raise DeploymentError("task runner hash mismatch")
        try:
            task = ET.fromstring(desired_xml)
        except ET.ParseError as exc:
            raise DeploymentError("task identity invalid") from exc
        children = lambda element: list(element) if element is not None else []
        triggers = next(
            (item for item in task.iter() if item.tag.rsplit("}", 1)[-1] == "Triggers"),
            None,
        )
        actions = next(
            (item for item in task.iter() if item.tag.rsplit("}", 1)[-1] == "Actions"),
            None,
        )
        action_items = children(actions)
        exec_fields = (
            {
                item.tag.rsplit("}", 1)[-1]: item.text or ""
                for item in children(action_items[0])
            }
            if len(action_items) == 1
            else {}
        )
        if (
            len(children(triggers)) != 1
            or len(action_items) != 1
            or action_items[0].tag.rsplit("}", 1)[-1] != "Exec"
            or set(exec_fields) != {"Command", "Arguments"}
        ):
            raise DeploymentError("task identity invalid")
        expected_arguments = (
            f'-NoProfile -NonInteractive -File "{runner_path}" sentinel '
            f'--state-root "{state_root}" --site-url "{site_url}" '
            f"--release-id {release_id} --pointer-revision {revision} "
            f"--config-sha256 {runtime_hashes['config_sha256']} "
            f"--pointer-sha256 {runtime_hashes['pointer_sha256']} "
            f"--task-sha256 {runtime_hashes['task_sha256']} "
            f"--source-sha256 {runtime_hashes['source_sha256']}"
        )
        if (
            exec_fields["Command"] != command_path
            or exec_fields["Arguments"] != expected_arguments
        ):
            raise DeploymentError("task identity binding invalid")
        return name, desired_xml, revision

    def snapshot(task_identity: object) -> object:
        name, _, _ = task_fields(task_identity)
        return runner("snapshot", name, None)

    def apply(task_identity: object, revision: int) -> object:
        name, desired_xml, bound_revision = task_fields(task_identity)
        if revision != bound_revision:
            raise DeploymentError("task revision binding invalid")
        runner("apply", name, {"xml": desired_xml, "revision": revision})
        return task_identity

    def restore(task_identity: object, task_snapshot: object) -> object:
        name, _, _ = task_fields(task_identity)
        runner("restore", name, task_snapshot)
        return task_identity

    return TaskMutationProtocol(snapshot=snapshot, apply=apply, restore=restore)


def _write_journal(
    layout: activation.ActivationLayout,
    operation: str,
    phase: str,
    revision: int,
    evidence: Mapping[str, Any] | None = None,
) -> Path:
    path = layout.pointer_directory / "deployment-journal.json"
    if evidence is None and path.is_file():
        try:
            previous = json.loads(path.read_bytes())
            if (
                previous.get("operation") == operation
                and previous.get("revision") in {revision, revision - 1}
                and isinstance(previous.get("evidence"), dict)
            ):
                evidence = previous["evidence"]
        except (OSError, ValueError, json.JSONDecodeError):
            evidence = None
    raw = _canonical(
        {
            "schema": 1,
            "platform": "zcode",
            "operation": operation,
            "phase": phase,
            "revision": revision,
            "namespace": layout.namespace.key,
            "evidence": dict(evidence or {}),
        }
    )
    descriptor, temporary = tempfile.mkstemp(
        prefix=".journal-", dir=layout.pointer_directory
    )
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return path


def _deployment_journal(layout: activation.ActivationLayout) -> dict[str, Any] | None:
    path = layout.pointer_directory / "deployment-journal.json"
    if not path.exists():
        return None
    try:
        value = json.loads(path.read_bytes())
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise DeploymentError("deployment journal invalid") from exc
    if (
        not isinstance(value, dict)
        or value.get("schema") != 1
        or value.get("platform") != "zcode"
        or value.get("namespace") != layout.namespace.key
        or value.get("operation") not in {"activate", "rollback", "recover"}
        or not isinstance(value.get("phase"), str)
        or type(value.get("revision")) is not int
        or not isinstance(value.get("evidence"), dict)
    ):
        raise DeploymentError("deployment journal invalid")
    return value


def _require_journal_ready(layout: activation.ActivationLayout) -> None:
    journal = _deployment_journal(layout)
    if journal is not None and journal["phase"] not in {
        "completed",
        "compensated",
        "recovered",
    }:
        raise DeploymentError("deployment recovery required")


def _persist_task_snapshot(
    layout: activation.ActivationLayout,
    operation: str,
    revision: int,
    task_identity: object,
    snapshot: object,
) -> Path:
    raw = _canonical(
        {
            "operation": operation,
            "revision": revision,
            "task_identity_sha256": hashlib.sha256(
                _canonical(task_identity)
            ).hexdigest(),
            "snapshot": snapshot,
        }
    )
    digest = hashlib.sha256(raw).hexdigest()
    path = layout.pointer_directory / "b" / f"task.{operation}.{revision}.{digest}.json"
    if path.exists():
        if path.read_bytes() != raw:
            raise DeploymentError("task snapshot collision")
    else:
        _write_exclusive(path, raw)
    return path


def _compensate(
    layout: activation.ActivationLayout,
    matrix: identity.CapabilityMatrix,
    *,
    operation: str,
    task_identity: object,
    task_protocol: TaskMutationProtocol | None,
    task_snapshot: object,
    old_raw: bytes | None,
    switched_revision: int,
    switched_hash: str,
) -> None:
    task_restored = task_protocol is None
    if task_protocol is not None:
        try:
            task_restored = (
                task_protocol.restore(task_identity, task_snapshot) == task_identity
            )
        except Exception:  # noqa: BLE001 - injected task providers may raise arbitrary errors.
            task_restored = False
    pointer_restored = False
    try:
        if old_raw is None:
            _remove_pointer(
                layout,
                matrix,
                expected_revision=switched_revision,
                expected_raw_sha256=switched_hash,
            )
            pointer_restored = True
        else:
            prior = json.loads(old_raw)
            compensation = activation.PointerRecord(
                switched_revision + 1,
                prior["release_id"],
                prior["tree_sha256"],
                layout.namespace.key,
            )
            with activation.switch_pointer(
                layout,
                matrix,
                compensation,
                expected_revision=switched_revision,
                expected_raw_sha256=switched_hash,
            ):
                pointer_restored = True
    except (OSError, RuntimeError, ValueError, activation.ActivationError):
        pointer_restored = False
    phase = (
        "compensated" if task_restored and pointer_restored else "compensation-failed"
    )
    try:
        _write_journal(layout, operation, phase, switched_revision + 1)
    except OSError:
        pass
    if not task_restored or not pointer_restored:
        raise DeploymentError("activation compensation failed") from None


def _verify_installed(installed: InstalledRelease) -> dict[str, Any]:
    try:
        manifest = packaging._validate_manifest(
            json.loads(_read_bytes(installed.directory / "MANIFEST.json"))
        )
        inventory = _inventory_directory(installed.directory)
        release = inventory.pop("RELEASE.json", None)
        if (
            release is None
            or inventory != packaging._expected_extracted(manifest)
            or manifest["tree_sha256"] != installed.tree_sha256
            or manifest["variant"] != installed.variant
        ):
            raise DeploymentError("installed release drift")
        return manifest
    except (OSError, TypeError, ValueError, packaging.PackagingError) as exc:
        if isinstance(exc, DeploymentError):
            raise
        raise DeploymentError("installed release verification failed") from exc


def _native_skill_source(installed: InstalledRelease) -> Path:
    nested = installed.directory / "project" / ".zcode" / "skills" / "mb-dispatch"
    source = nested if nested.is_dir() else installed.directory
    if not (source / "SKILL.md").is_file():
        raise DeploymentError("native skill payload missing")
    _inventory_directory(source)
    return source


def _prepare_native_skill_mutation(
    installed: InstalledRelease,
    resolved_root: Path,
    pointer_backup: Path,
    revision: int,
) -> NativeSkillMutation:
    source = _native_skill_source(installed)
    resolved_root.parent.mkdir(parents=True, exist_ok=True)
    staging = resolved_root.parent / f".mb-dispatch.stage.{revision}"
    prior = Path(f"{pointer_backup}.skill")
    absent = Path(f"{pointer_backup}.skill.absent")
    if any(path.exists() or path.is_symlink() for path in (staging, prior, absent)):
        raise DeploymentError("native skill staging collision")
    shutil.copytree(_access_path(source), staging, copy_function=shutil.copy2)
    if _inventory_directory(staging) != _inventory_directory(source):
        raise DeploymentError("native skill staging verification failed")
    if resolved_root.exists() or resolved_root.is_symlink():
        _inventory_directory(resolved_root)
        shutil.copytree(
            _access_path(resolved_root),
            _access_path(prior),
            copy_function=shutil.copy2,
        )
    else:
        _write_exclusive(absent, b"absent\n")
    return NativeSkillMutation(resolved_root, staging, prior, absent)


def _apply_native_skill_mutation(mutation: NativeSkillMutation) -> None:
    retired = mutation.resolved_root.parent / ".mb-dispatch.retired"
    if retired.exists() or retired.is_symlink():
        raise DeploymentError("native skill retired-path collision")
    had_current = mutation.resolved_root.exists() or mutation.resolved_root.is_symlink()
    if mutation.prior_root.exists():
        if not had_current or _inventory_directory(
            mutation.resolved_root
        ) != _inventory_directory(mutation.prior_root):
            raise DeploymentError("native skill root changed before switch")
    elif not mutation.prior_absent.is_file() or had_current:
        raise DeploymentError("native skill root changed before switch")
    try:
        if had_current:
            os.replace(mutation.resolved_root, retired)
        if mutation.staging_root is not None:
            os.replace(mutation.staging_root, mutation.resolved_root)
        if retired.exists():
            shutil.rmtree(retired)
    except BaseException:
        if not mutation.resolved_root.exists() and retired.exists():
            os.replace(retired, mutation.resolved_root)
        raise


def _restore_native_skill_mutation(mutation: NativeSkillMutation) -> bool:
    retired = mutation.resolved_root.parent / ".mb-dispatch.compensating"
    try:
        if retired.exists() or retired.is_symlink():
            return False
        if mutation.resolved_root.exists() or mutation.resolved_root.is_symlink():
            os.replace(mutation.resolved_root, retired)
        if mutation.prior_root.exists():
            shutil.copytree(
                _access_path(mutation.prior_root),
                _access_path(mutation.resolved_root),
                copy_function=shutil.copy2,
            )
        elif not mutation.prior_absent.is_file():
            raise DeploymentError("native skill backup missing")
        if retired.exists():
            shutil.rmtree(retired)
        return True
    except (OSError, RuntimeError, ValueError, packaging.PackagingError):
        if not mutation.resolved_root.exists() and retired.exists():
            try:
                os.replace(retired, mutation.resolved_root)
            except OSError:
                pass
        return False


def _discard_native_skill_mutation(mutation: NativeSkillMutation) -> None:
    if mutation.staging_root is not None and mutation.staging_root.exists():
        shutil.rmtree(mutation.staging_root)
    if mutation.prior_root.exists():
        shutil.rmtree(mutation.prior_root)
    if mutation.prior_absent.exists():
        mutation.prior_absent.unlink()


def _prepare_native_skill_restore(
    resolved_root: Path, pointer_backup: Path, revision: int
) -> NativeSkillMutation | None:
    desired = Path(f"{pointer_backup}.skill")
    desired_absent = Path(f"{pointer_backup}.skill.absent")
    if not desired.exists() and not desired_absent.is_file():
        return None
    staging = resolved_root.parent / f".mb-dispatch.rollback-stage.{revision}"
    current = resolved_root.parent / f".mb-dispatch.rollback-current.{revision}"
    current_absent = Path(f"{current}.absent")
    if any(
        path.exists() or path.is_symlink()
        for path in (staging, current, current_absent)
    ):
        raise DeploymentError("native rollback staging collision")
    desired_stage = None
    if desired.exists():
        shutil.copytree(
            _access_path(desired),
            _access_path(staging),
            copy_function=shutil.copy2,
        )
        desired_stage = staging
    if resolved_root.exists() or resolved_root.is_symlink():
        _inventory_directory(resolved_root)
        shutil.copytree(
            _access_path(resolved_root),
            _access_path(current),
            copy_function=shutil.copy2,
        )
    else:
        _write_exclusive(current_absent, b"absent\n")
    return NativeSkillMutation(resolved_root, desired_stage, current, current_absent)


def prepare_layout(
    root: Path,
    namespace: identity.ConsumerNamespace,
    *,
    codex_shared_root: Path = DEFAULT_CODEX_SHARED_ROOT,
    resolver_evidence: Mapping[str, Any] | None = None,
    execute: bool = False,
) -> activation.ActivationLayout | dict[str, Any]:
    evidence = validate_zcode_isolation(
        root,
        codex_shared_root=codex_shared_root,
        resolver_evidence=resolver_evidence,
    )
    if not evidence["resolver_isolated"]:
        raise DeploymentError("resolver isolation evidence required")
    if not execute:
        return {**evidence, "operation": "prepare-layout", "would_execute": True}
    site_root = (
        root
        / "platform=zcode"
        / f"schema={namespace.schema}"
        / f"site={namespace.site_key}"
    )
    (site_root / "pointer" / "b").mkdir(parents=True, exist_ok=True)
    (site_root / "releases").mkdir(parents=True, exist_ok=True)
    return activation.ActivationLayout.from_root(root, namespace)


def _validated_layout(
    layout: activation.ActivationLayout,
    codex_shared_root: Path,
    resolver_evidence: Mapping[str, Any] | None,
) -> activation.ActivationLayout:
    if not isinstance(layout, activation.ActivationLayout):
        raise DeploymentError("noncanonical activation layout")
    try:
        evidence = validate_zcode_isolation(
            layout.root,
            codex_shared_root=codex_shared_root,
            resolver_evidence=resolver_evidence,
        )
        if not evidence["resolver_isolated"]:
            raise DeploymentError("resolver isolation evidence required")
        canonical = activation.ActivationLayout.from_root(layout.root, layout.namespace)
    except DeploymentError:
        raise
    except (OSError, RuntimeError, ValueError, activation.ActivationError):
        raise DeploymentError("noncanonical activation layout") from None
    if layout != canonical:
        raise DeploymentError("noncanonical activation layout")
    return canonical


def install_without_switch(
    archive_path: Path,
    trusted_sha256: str,
    layout: activation.ActivationLayout,
    *,
    release_id: str,
    revision: int,
    execute: bool = False,
    codex_shared_root: Path = DEFAULT_CODEX_SHARED_ROOT,
    resolver_evidence: Mapping[str, Any] | None = None,
) -> InstalledRelease | dict[str, Any]:
    layout = _validated_layout(layout, codex_shared_root, resolver_evidence)
    if not execute:
        return {
            "platform": "zcode",
            "operation": "install-without-switch",
            "release_id": release_id,
            "would_execute": True,
        }
    try:
        raw = archive_path.read_bytes()
        manifest, _ = packaging.audit_zip(raw, trusted_sha256)
        expected_release_id = f"zcode-{manifest['variant']}-{manifest['version']}"
        if release_id != expected_release_id:
            raise DeploymentError("release id does not bind archive version")
        record = activation.PointerRecord(
            revision, release_id, manifest["tree_sha256"], layout.namespace.key
        )
        destination = layout.releases / release_id
        marker = activation._release_marker(record)
        if destination.exists():
            if _read_bytes(destination / "RELEASE.json") != marker or _read_bytes(
                destination / "MANIFEST.json"
            ) != _canonical(manifest):
                raise DeploymentError("release id collision")
            installed = InstalledRelease(
                release_id, manifest["tree_sha256"], manifest["variant"], destination
            )
            _verify_installed(installed)
            return installed
        with tempfile.TemporaryDirectory(prefix=".zi-", dir=layout.root) as temporary:
            _, extracted = packaging.extract_verified_zip(
                raw, trusted_sha256, Path(temporary).resolve()
            )
            _write_exclusive(extracted / "RELEASE.json", marker)
            os.replace(extracted, destination)
        installed = InstalledRelease(
            release_id, manifest["tree_sha256"], manifest["variant"], destination
        )
        _verify_installed(installed)
        return installed
    except (
        OSError,
        ValueError,
        activation.ActivationError,
        packaging.PackagingError,
    ) as exc:
        if isinstance(exc, DeploymentError):
            raise
        raise DeploymentError("install failed") from exc


def _backup_pointer(layout: activation.ActivationLayout, raw: bytes) -> Path:
    digest = hashlib.sha256(raw).hexdigest()
    record = json.loads(raw)
    # Keep the exact digest while staying below legacy Windows MAX_PATH.
    backup_directory = layout.pointer_directory / "b"
    backup_directory.mkdir(exist_ok=True)
    backup = backup_directory / f"{record['revision']}.{digest}.json"
    if backup.exists():
        if backup.read_bytes() != raw:
            raise DeploymentError("pointer backup collision")
    else:
        _write_exclusive(backup, raw)
    return backup


def _backup_absent_pointer(layout: activation.ActivationLayout) -> Path:
    backup = layout.pointer_directory / "b" / f"absent.{ABSENT_POINTER_SHA256}.json"
    raw = _canonical(
        {
            "namespace_key": layout.namespace.key,
            "platform": "zcode",
            "state": "absent",
        }
    )
    if backup.exists():
        if backup.read_bytes() != raw:
            raise DeploymentError("pointer backup collision")
    else:
        _write_exclusive(backup, raw)
    return backup


def _switch_pointer_from_absent(
    layout: activation.ActivationLayout,
    matrix: identity.CapabilityMatrix,
    record: activation.PointerRecord,
) -> activation.ActivationBinding:
    """Atomically publish the first pointer without inventing a prior release."""

    adapter = activation._require_matrix(
        matrix, now=None, max_age=activation.timedelta(days=30)
    )
    expected_marker = activation._release_marker(record)
    if (
        _read_bytes(layout.releases / record.release_id / "RELEASE.json")
        != expected_marker
    ):
        raise DeploymentError("installed release marker mismatch")
    temporary = layout.pointer_directory / f".genesis-{os.getpid()}.tmp"
    try:
        with adapter.SiteLock(layout.lock) as site_lock:
            site_lock.validate()
            if layout.pointer.exists() or layout.pointer.is_symlink():
                raise DeploymentError("pointer changed before genesis")
            if layout.journal.exists() or layout.journal.is_symlink():
                raise DeploymentError("pointer journal blocks genesis")
            _write_exclusive(temporary, record.encoded())
            try:
                os.link(temporary, layout.pointer)
            finally:
                temporary.unlink(missing_ok=True)
            site_lock.validate()
            adapter.fsync_directory(layout.pointer_directory)
    except DeploymentError:
        raise
    except (OSError, RuntimeError, ValueError, activation.ActivationError) as exc:
        temporary.unlink(missing_ok=True)
        raise DeploymentError("initial pointer switch failed") from exc
    return activation.read_activation(layout)


def _remove_pointer(
    layout: activation.ActivationLayout,
    matrix: identity.CapabilityMatrix,
    *,
    expected_revision: int,
    expected_raw_sha256: str,
) -> None:
    """CAS-remove a live pointer when restoring the pre-install absent state."""

    adapter = activation._require_matrix(
        matrix, now=None, max_age=activation.timedelta(days=30)
    )
    try:
        with adapter.SiteLock(layout.lock) as site_lock:
            site_lock.validate()
            raw = layout.pointer.read_bytes()
            record = json.loads(raw)
            if (
                record.get("revision") != expected_revision
                or hashlib.sha256(raw).hexdigest() != expected_raw_sha256
            ):
                raise DeploymentError("pointer changed before absent restore")
            layout.pointer.unlink()
            site_lock.validate()
            adapter.fsync_directory(layout.pointer_directory)
    except DeploymentError:
        raise
    except (OSError, RuntimeError, ValueError, activation.ActivationError) as exc:
        raise DeploymentError("absent pointer restore failed") from exc


def _is_absent_backup(
    layout: activation.ActivationLayout, path: Path, raw: bytes
) -> bool:
    expected = _canonical(
        {
            "namespace_key": layout.namespace.key,
            "platform": "zcode",
            "state": "absent",
        }
    )
    return path.name == f"absent.{ABSENT_POINTER_SHA256}.json" and raw == expected


def _rollback_to_absent(
    layout: activation.ActivationLayout,
    matrix: identity.CapabilityMatrix,
    *,
    backup_path: Path,
    expected_revision: int,
    expected_raw_sha256: str,
    task_identity: object | None,
    protocol: TaskMutationProtocol | None,
    resolver_evidence: Mapping[str, Any] | None,
) -> dict[str, Any]:
    old_raw = layout.pointer.read_bytes()
    old = json.loads(old_raw)
    if (
        old.get("revision") != expected_revision
        or hashlib.sha256(old_raw).hexdigest() != expected_raw_sha256
    ):
        raise DeploymentError("pointer changed before absent rollback")
    current_backup = _backup_pointer(layout, old_raw)
    native_mutation = None
    if resolver_evidence is not None:
        native_mutation = _prepare_native_skill_restore(
            Path(resolver_evidence["resolved_skill_root"]),
            backup_path,
            expected_revision + 1,
        )
    task_snapshot = protocol.snapshot(task_identity) if protocol is not None else None
    task_backup = (
        _persist_task_snapshot(
            layout, "rollback", expected_revision, task_identity, task_snapshot
        )
        if protocol is not None
        else None
    )
    recovery_evidence = {
        "backup": str(backup_path.relative_to(layout.pointer_directory)),
        "current_backup": str(current_backup.relative_to(layout.pointer_directory)),
        "expected_raw_sha256": expected_raw_sha256,
        "expected_revision": expected_revision,
        "resolved_skill_root": (
            str(native_mutation.resolved_root) if native_mutation is not None else None
        ),
        "target_state": "absent",
        "task_backup": (
            str(task_backup.relative_to(layout.pointer_directory))
            if task_backup is not None
            else None
        ),
    }
    _write_journal(layout, "rollback", "prepared", expected_revision, recovery_evidence)
    pointer_removed = False
    native_applied = False
    try:
        _remove_pointer(
            layout,
            matrix,
            expected_revision=expected_revision,
            expected_raw_sha256=expected_raw_sha256,
        )
        pointer_removed = True
        _write_journal(layout, "rollback", "pointer-removed", expected_revision + 1)
        if native_mutation is not None:
            _apply_native_skill_mutation(native_mutation)
            native_applied = True
            _write_journal(
                layout, "rollback", "native-skill-removed", expected_revision + 1
            )
        if (
            protocol is not None
            and protocol.apply(task_identity, expected_revision + 1) != task_identity
        ):
            raise DeploymentError("task apply identity mismatch")
        _write_journal(layout, "rollback", "task-applied", expected_revision + 1)
        _write_journal(layout, "rollback", "completed", expected_revision + 1)
        if native_mutation is not None:
            _discard_native_skill_mutation(native_mutation)
        return {
            "platform": "zcode",
            "release_id": None,
            "revision": expected_revision + 1,
            "cache_generation": expected_revision + 1,
            "task_identity": task_identity,
            "resolved_skill_root": (
                str(native_mutation.resolved_root)
                if native_mutation is not None
                else None
            ),
            "pointer_state": "absent",
        }
    except Exception:  # noqa: BLE001 - compensate every post-removal failure.
        task_restored = protocol is None
        if protocol is not None:
            try:
                task_restored = (
                    protocol.restore(task_identity, task_snapshot) == task_identity
                )
            except Exception:  # noqa: BLE001
                task_restored = False
        native_restored = (
            native_mutation is None
            or not native_applied
            or _restore_native_skill_mutation(native_mutation)
        )
        pointer_restored = not pointer_removed
        if pointer_removed:
            try:
                restored = activation.PointerRecord(
                    expected_revision + 1,
                    old["release_id"],
                    old["tree_sha256"],
                    layout.namespace.key,
                )
                binding = _switch_pointer_from_absent(layout, matrix, restored)
                binding.close()
                pointer_restored = True
            except Exception:  # noqa: BLE001
                pointer_restored = False
        if native_mutation is not None and not native_applied:
            try:
                _discard_native_skill_mutation(native_mutation)
            except OSError:
                native_restored = False
        if not (task_restored and native_restored and pointer_restored):
            raise DeploymentError("rollback compensation failed") from None
        raise DeploymentError("rollback failed; task and pointer restored") from None


def activate_installed(
    layout: activation.ActivationLayout,
    matrix: identity.CapabilityMatrix,
    installed: InstalledRelease,
    *,
    expected_revision: int,
    expected_raw_sha256: str,
    execute: bool = False,
    task_identity: object | None = None,
    task_protocol: TaskMutationProtocol | None = None,
    codex_shared_root: Path = DEFAULT_CODEX_SHARED_ROOT,
    resolver_evidence: Mapping[str, Any] | None = None,
    _crash_at: str | None = None,
) -> dict[str, Any]:
    layout = _validated_layout(layout, codex_shared_root, resolver_evidence)
    if installed.variant != "native":
        raise DeploymentError("only native releases may be activated")
    if not execute:
        return {
            "platform": "zcode",
            "operation": "activate",
            "release_id": installed.release_id,
            "would_execute": True,
        }
    if installed.directory != layout.releases / installed.release_id:
        raise DeploymentError("installed release path rejected")
    protocol = _task_protocol(task_protocol)
    if task_identity is not None and protocol is None:
        raise DeploymentError("task mutation protocol required")
    if protocol is not None and task_identity is None:
        raise DeploymentError("task identity required")
    _require_journal_ready(layout)
    _verify_installed(installed)
    genesis = expected_revision == -1 and expected_raw_sha256 == ABSENT_POINTER_SHA256
    if genesis:
        if layout.pointer.exists() or layout.pointer.is_symlink():
            raise DeploymentError("pointer changed before genesis")
        old_raw = None
        backup = _backup_absent_pointer(layout)
    else:
        old_raw = layout.pointer.read_bytes()
        if hashlib.sha256(old_raw).hexdigest() != expected_raw_sha256:
            raise DeploymentError("pointer changed before backup")
        backup = _backup_pointer(layout, old_raw)
    native_mutation = None
    if installed.variant == "native":
        if resolver_evidence is None:
            raise DeploymentError("resolver isolation evidence required")
        native_mutation = _prepare_native_skill_mutation(
            installed,
            Path(resolver_evidence["resolved_skill_root"]),
            backup,
            expected_revision + 1,
        )
    new_record = activation.PointerRecord(
        expected_revision + 1,
        installed.release_id,
        installed.tree_sha256,
        layout.namespace.key,
    )
    try:
        task_snapshot = (
            protocol.snapshot(task_identity) if protocol is not None else None
        )
        task_backup = (
            _persist_task_snapshot(
                layout, "activate", expected_revision, task_identity, task_snapshot
            )
            if protocol is not None
            else None
        )
        recovery_evidence = {
            "backup": str(backup.relative_to(layout.pointer_directory)),
            "expected_raw_sha256": expected_raw_sha256,
            "expected_revision": expected_revision,
            "release_id": installed.release_id,
            "resolved_skill_root": (
                str(Path(resolver_evidence["resolved_skill_root"]))
                if resolver_evidence is not None
                else None
            ),
            "task_backup": (
                str(task_backup.relative_to(layout.pointer_directory))
                if task_backup is not None
                else None
            ),
            "tree_sha256": installed.tree_sha256,
        }
        journal = _write_journal(
            layout,
            "activate",
            "prepared",
            expected_revision,
            recovery_evidence,
        )
    except Exception as exc:
        if native_mutation is not None:
            try:
                _discard_native_skill_mutation(native_mutation)
            except OSError:
                pass
        raise DeploymentError("activation preparation failed") from exc
    try:
        if genesis:
            binding = _switch_pointer_from_absent(layout, matrix, new_record)
        else:
            binding = activation.switch_pointer(
                layout,
                matrix,
                new_record,
                expected_revision=expected_revision,
                expected_raw_sha256=expected_raw_sha256,
            )
        switched_hash = binding.pointer_raw_sha256
        binding.close()
        recovery_evidence["switched_raw_sha256"] = switched_hash
        if _crash_at == "after-pointer-switch":
            os._exit(91)
        _write_journal(
            layout,
            "activate",
            "pointer-switched",
            new_record.revision,
            recovery_evidence,
        )
        if native_mutation is not None:
            _apply_native_skill_mutation(native_mutation)
            native_applied = True
            if _crash_at == "after-native-switch":
                os._exit(91)
            _write_journal(
                layout, "activate", "native-skill-switched", new_record.revision
            )
        result = {
            "platform": "zcode",
            "release_id": binding.pointer.release_id,
            "revision": binding.pointer.revision,
            "cache_generation": binding.pointer.revision,
            "pointer_raw_sha256": binding.pointer_raw_sha256,
            "backup": str(backup),
            "task_identity": task_identity,
            "task_backup": str(task_backup) if task_backup is not None else None,
            "journal": str(journal),
            "resolved_skill_root": (
                str(native_mutation.resolved_root)
                if native_mutation is not None
                else None
            ),
        }
        if (
            protocol is not None
            and protocol.apply(task_identity, new_record.revision) != task_identity
        ):
            raise DeploymentError("task apply identity mismatch")
        _write_journal(layout, "activate", "task-applied", new_record.revision)
        _write_journal(layout, "activate", "completed", new_record.revision)
        return result
    except Exception:  # noqa: BLE001 - every post-switch provider failure requires compensation.
        if "switched_hash" in locals():
            native_restored = (
                native_mutation is None
                or "native_applied" not in locals()
                or _restore_native_skill_mutation(native_mutation)
            )
            _compensate(
                layout,
                matrix,
                operation="activate",
                task_identity=task_identity,
                task_protocol=protocol,
                task_snapshot=task_snapshot,
                old_raw=old_raw,
                switched_revision=new_record.revision,
                switched_hash=switched_hash,
            )
            if native_mutation is not None and "native_applied" not in locals():
                try:
                    _discard_native_skill_mutation(native_mutation)
                except OSError:
                    pass
            if not native_restored:
                raise DeploymentError("activation compensation failed") from None
            raise DeploymentError(
                "activation failed; task and pointer restored"
            ) from None
        if native_mutation is not None:
            try:
                _discard_native_skill_mutation(native_mutation)
            except OSError:
                pass
        raise DeploymentError("activation failed") from None


def rollback(
    layout: activation.ActivationLayout,
    matrix: identity.CapabilityMatrix,
    *,
    backup_path: Path,
    expected_revision: int,
    expected_raw_sha256: str,
    execute: bool = False,
    task_identity: object | None = None,
    task_protocol: TaskMutationProtocol | None = None,
    codex_shared_root: Path = DEFAULT_CODEX_SHARED_ROOT,
    resolver_evidence: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    layout = _validated_layout(layout, codex_shared_root, resolver_evidence)
    if not execute:
        return {
            "platform": "zcode",
            "operation": "rollback",
            "backup": str(backup_path),
            "would_execute": True,
        }
    try:
        protocol = _task_protocol(task_protocol)
        if task_identity is not None and protocol is None:
            raise DeploymentError("task mutation protocol required")
        if protocol is not None and task_identity is None:
            raise DeploymentError("task identity required")
        _require_journal_ready(layout)
        backup_root = layout.pointer_directory / "b"
        resolved = backup_path.resolve(strict=True)
        if resolved.parent != backup_root.resolve(strict=True):
            raise DeploymentError("backup path rejected")
        raw = resolved.read_bytes()
        if _is_absent_backup(layout, resolved, raw):
            return _rollback_to_absent(
                layout,
                matrix,
                backup_path=resolved,
                expected_revision=expected_revision,
                expected_raw_sha256=expected_raw_sha256,
                task_identity=task_identity,
                protocol=protocol,
                resolver_evidence=resolver_evidence,
            )
        digest = hashlib.sha256(raw).hexdigest()
        prior = json.loads(raw)
        if resolved.name != f"{prior['revision']}.{digest}.json":
            raise DeploymentError("backup identity mismatch")
        old_raw = layout.pointer.read_bytes()
        current_backup = _backup_pointer(layout, old_raw)
        native_mutation = None
        if resolver_evidence is not None:
            native_mutation = _prepare_native_skill_restore(
                Path(resolver_evidence["resolved_skill_root"]),
                resolved,
                expected_revision + 1,
            )
        task_snapshot = (
            protocol.snapshot(task_identity) if protocol is not None else None
        )
        task_backup = (
            _persist_task_snapshot(
                layout, "rollback", expected_revision, task_identity, task_snapshot
            )
            if protocol is not None
            else None
        )
        recovery_evidence = {
            "backup": str(resolved.relative_to(layout.pointer_directory)),
            "current_backup": str(current_backup.relative_to(layout.pointer_directory)),
            "expected_raw_sha256": expected_raw_sha256,
            "expected_revision": expected_revision,
            "resolved_skill_root": (
                str(native_mutation.resolved_root)
                if native_mutation is not None
                else None
            ),
            "target_state": "release",
            "task_backup": (
                str(task_backup.relative_to(layout.pointer_directory))
                if task_backup is not None
                else None
            ),
        }
        _write_journal(
            layout, "rollback", "prepared", expected_revision, recovery_evidence
        )
        record = activation.PointerRecord(
            expected_revision + 1,
            prior["release_id"],
            prior["tree_sha256"],
            layout.namespace.key,
        )
        binding = activation.switch_pointer(
            layout,
            matrix,
            record,
            expected_revision=expected_revision,
            expected_raw_sha256=expected_raw_sha256,
        )
        switched_hash = binding.pointer_raw_sha256
        binding.close()
        recovery_evidence["switched_raw_sha256"] = switched_hash
        _write_journal(
            layout,
            "rollback",
            "pointer-switched",
            record.revision,
            recovery_evidence,
        )
        if native_mutation is not None:
            _apply_native_skill_mutation(native_mutation)
            native_applied = True
            _write_journal(layout, "rollback", "native-skill-switched", record.revision)
        if (
            protocol is not None
            and protocol.apply(task_identity, record.revision) != task_identity
        ):
            raise DeploymentError("task apply identity mismatch")
        _write_journal(layout, "rollback", "task-applied", record.revision)
        _write_journal(layout, "rollback", "completed", record.revision)
        if native_mutation is not None:
            if native_mutation.prior_root.exists():
                shutil.rmtree(native_mutation.prior_root)
            if native_mutation.prior_absent.exists():
                native_mutation.prior_absent.unlink()
        return {
            "platform": "zcode",
            "release_id": record.release_id,
            "revision": record.revision,
            "cache_generation": record.revision,
            "task_identity": task_identity,
            "resolved_skill_root": (
                str(native_mutation.resolved_root)
                if native_mutation is not None
                else None
            ),
        }
    except Exception as exc:
        if "switched_hash" in locals():
            native_restored = (
                native_mutation is None
                or "native_applied" not in locals()
                or _restore_native_skill_mutation(native_mutation)
            )
            _compensate(
                layout,
                matrix,
                operation="rollback",
                task_identity=task_identity,
                task_protocol=protocol,
                task_snapshot=task_snapshot,
                old_raw=old_raw,
                switched_revision=record.revision,
                switched_hash=switched_hash,
            )
            if not native_restored:
                raise DeploymentError("rollback compensation failed") from None
            raise DeploymentError(
                "rollback failed; task and pointer restored"
            ) from None
        if isinstance(exc, DeploymentError):
            raise
        raise DeploymentError("rollback failed") from exc


def recover_deployment(
    layout: activation.ActivationLayout,
    matrix: identity.CapabilityMatrix,
    *,
    execute: bool = False,
    task_identity: object | None = None,
    task_protocol: TaskMutationProtocol | None = None,
    codex_shared_root: Path = DEFAULT_CODEX_SHARED_ROOT,
    resolver_evidence: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Recover a journaled activation, rejecting any state not proven by evidence."""

    layout = _validated_layout(layout, codex_shared_root, resolver_evidence)
    journal = _deployment_journal(layout)
    if journal is None:
        raise DeploymentError("deployment journal missing")
    if journal["phase"] in {"completed", "compensated", "recovered"}:
        return {"platform": "zcode", "operation": "recover", "phase": journal["phase"]}
    if not execute:
        return {"platform": "zcode", "operation": "recover", "would_execute": True}
    evidence = journal["evidence"]
    if journal["operation"] == "rollback":
        required = {
            "backup",
            "current_backup",
            "expected_raw_sha256",
            "expected_revision",
            "resolved_skill_root",
            "target_state",
            "task_backup",
        }
        if not required.issubset(evidence) or evidence["target_state"] not in {
            "absent",
            "release",
        }:
            raise DeploymentError("deployment recovery evidence incomplete")
        backup_root = (layout.pointer_directory / "b").resolve(strict=True)
        current_backup = (
            layout.pointer_directory / evidence["current_backup"]
        ).resolve(strict=True)
        if current_backup.parent != backup_root:
            raise DeploymentError("deployment recovery evidence invalid")
        current_raw = current_backup.read_bytes()
        current = json.loads(current_raw)
        expected_revision = evidence["expected_revision"]
        resolved_value = evidence["resolved_skill_root"]
        mutation = None
        if isinstance(resolved_value, str):
            resolved_path = Path(resolved_value)
            mutation = NativeSkillMutation(
                resolved_path,
                resolved_path.parent
                / f".mb-dispatch.rollback-stage.{expected_revision + 1}",
                resolved_path.parent
                / f".mb-dispatch.rollback-current.{expected_revision + 1}",
                Path(
                    f"{resolved_path.parent / f'.mb-dispatch.rollback-current.{expected_revision + 1}'}.absent"
                ),
            )
        pointer_raw = layout.pointer.read_bytes() if layout.pointer.is_file() else None
        if pointer_raw == current_raw:
            if mutation is not None:
                _discard_native_skill_mutation(mutation)
            _write_journal(layout, "recover", "recovered", expected_revision, evidence)
            return {
                "platform": "zcode",
                "operation": "recover",
                "phase": "recovered",
            }
        target_state = evidence["target_state"]
        desired_raw = None
        if target_state == "release":
            desired_backup = (layout.pointer_directory / evidence["backup"]).resolve(
                strict=True
            )
            if desired_backup.parent != backup_root:
                raise DeploymentError("deployment recovery evidence invalid")
            desired = json.loads(desired_backup.read_bytes())
            desired_record = activation.PointerRecord(
                expected_revision + 1,
                desired["release_id"],
                desired["tree_sha256"],
                layout.namespace.key,
            )
            desired_raw = desired_record.encoded()
        if (target_state == "absent" and pointer_raw is not None) or (
            target_state == "release" and pointer_raw != desired_raw
        ):
            raise DeploymentError("deployment recovery outcome unknown")
        task_backup_value = evidence["task_backup"]
        protocol = _task_protocol(task_protocol)
        task_snapshot = None
        if task_backup_value is not None:
            if protocol is None or task_identity is None:
                raise DeploymentError("task recovery protocol required")
            task_backup = (layout.pointer_directory / task_backup_value).resolve(
                strict=True
            )
            if task_backup.parent != backup_root:
                raise DeploymentError("task recovery evidence invalid")
            task_record = json.loads(task_backup.read_bytes())
            if (
                task_record.get("task_identity_sha256")
                != hashlib.sha256(_canonical(task_identity)).hexdigest()
            ):
                raise DeploymentError("task recovery identity mismatch")
            task_snapshot = task_record.get("snapshot")
        native_restored = True
        if mutation is not None:
            desired_skill = Path(
                f"{layout.pointer_directory / evidence['backup']}.skill"
            )
            desired_absent = Path(
                f"{layout.pointer_directory / evidence['backup']}.skill.absent"
            )
            resolved_inventory = (
                _inventory_directory(mutation.resolved_root)
                if mutation.resolved_root.is_dir()
                else None
            )
            current_inventory = (
                _inventory_directory(mutation.prior_root)
                if mutation.prior_root.is_dir()
                else None
            )
            desired_inventory = (
                _inventory_directory(desired_skill) if desired_skill.is_dir() else None
            )
            native_applied = (
                desired_inventory is not None
                and resolved_inventory == desired_inventory
                or desired_absent.is_file()
                and resolved_inventory is None
            )
            native_current = (
                current_inventory is not None
                and resolved_inventory == current_inventory
                or mutation.prior_absent.is_file()
                and resolved_inventory is None
            )
            if native_applied:
                native_restored = _restore_native_skill_mutation(mutation)
            elif not native_current:
                raise DeploymentError("native recovery outcome unknown")
        task_restored = protocol is None
        if protocol is not None:
            task_restored = (
                protocol.restore(task_identity, task_snapshot) == task_identity
            )
        restored = activation.PointerRecord(
            expected_revision + (1 if target_state == "absent" else 2),
            current["release_id"],
            current["tree_sha256"],
            layout.namespace.key,
        )
        if target_state == "absent":
            binding = _switch_pointer_from_absent(layout, matrix, restored)
        else:
            binding = activation.switch_pointer(
                layout,
                matrix,
                restored,
                expected_revision=expected_revision + 1,
                expected_raw_sha256=hashlib.sha256(pointer_raw).hexdigest(),
            )
        binding.close()
        if not native_restored or not task_restored:
            raise DeploymentError("deployment recovery failed")
        _write_journal(
            layout, "recover", "compensated", expected_revision + 1, evidence
        )
        return {
            "platform": "zcode",
            "operation": "recover",
            "phase": "compensated",
        }
    if journal["operation"] != "activate":
        raise DeploymentError("deployment recovery state unsupported")
    required = {
        "backup",
        "expected_raw_sha256",
        "expected_revision",
        "release_id",
        "resolved_skill_root",
        "task_backup",
        "tree_sha256",
    }
    if not required.issubset(evidence):
        raise DeploymentError("deployment recovery evidence incomplete")
    backup = layout.pointer_directory / evidence["backup"]
    try:
        backup = backup.resolve(strict=True)
        backup_root = (layout.pointer_directory / "b").resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as exc:
        raise DeploymentError("deployment recovery evidence invalid") from exc
    if backup.parent != backup_root:
        raise DeploymentError("deployment recovery evidence invalid")
    backup_raw = backup.read_bytes()
    old_raw = None if _is_absent_backup(layout, backup, backup_raw) else backup_raw
    expected_revision = evidence["expected_revision"]
    if type(expected_revision) is not int or expected_revision < -1:
        raise DeploymentError("deployment recovery evidence invalid")
    new_revision = expected_revision + 1
    new_record = activation.PointerRecord(
        new_revision,
        evidence["release_id"],
        evidence["tree_sha256"],
        layout.namespace.key,
    )
    resolved_value = evidence["resolved_skill_root"]
    recovery_mutation = None
    if isinstance(resolved_value, str):
        resolved_path = Path(resolved_value)
        recovery_mutation = NativeSkillMutation(
            resolved_path,
            resolved_path.parent / f".mb-dispatch.stage.{new_revision}",
            Path(f"{backup}.skill"),
            Path(f"{backup}.skill.absent"),
        )
    pointer_raw = layout.pointer.read_bytes() if layout.pointer.is_file() else None
    old_matches = (
        pointer_raw is None
        if old_raw is None
        else pointer_raw is not None
        and hashlib.sha256(pointer_raw).hexdigest() == evidence["expected_raw_sha256"]
    )
    if old_matches:
        if recovery_mutation is not None:
            _discard_native_skill_mutation(recovery_mutation)
        _write_journal(layout, "recover", "recovered", new_revision, evidence)
        return {"platform": "zcode", "operation": "recover", "phase": "recovered"}
    if pointer_raw is None or pointer_raw != new_record.encoded():
        raise DeploymentError("deployment recovery outcome unknown")
    switched_hash = hashlib.sha256(pointer_raw).hexdigest()
    recorded_hash = evidence.get("switched_raw_sha256")
    if recorded_hash is not None and recorded_hash != switched_hash:
        raise DeploymentError("deployment recovery outcome unknown")
    protocol = _task_protocol(task_protocol)
    task_backup_value = evidence["task_backup"]
    task_snapshot = None
    if task_backup_value is not None:
        if protocol is None or task_identity is None:
            raise DeploymentError("task recovery protocol required")
        task_backup = (layout.pointer_directory / task_backup_value).resolve(
            strict=True
        )
        if task_backup.parent != backup_root:
            raise DeploymentError("task recovery evidence invalid")
        task_record = json.loads(task_backup.read_bytes())
        if (
            task_record.get("task_identity_sha256")
            != hashlib.sha256(_canonical(task_identity)).hexdigest()
        ):
            raise DeploymentError("task recovery identity mismatch")
        task_snapshot = task_record.get("snapshot")
    native_restored = True
    native_applied = False
    if recovery_mutation is not None:
        installed = InstalledRelease(
            evidence["release_id"],
            evidence["tree_sha256"],
            "native",
            layout.releases / evidence["release_id"],
        )
        _verify_installed(installed)
        source_inventory = _inventory_directory(_native_skill_source(installed))
        resolved_exists = recovery_mutation.resolved_root.is_dir()
        resolved_inventory = (
            _inventory_directory(recovery_mutation.resolved_root)
            if resolved_exists
            else None
        )
        prior_inventory = (
            _inventory_directory(recovery_mutation.prior_root)
            if recovery_mutation.prior_root.is_dir()
            else None
        )
        prior_was_absent = recovery_mutation.prior_absent.is_file()
        if resolved_inventory == source_inventory and (
            prior_inventory is not None or prior_was_absent
        ):
            native_applied = True
        elif (
            prior_inventory is not None
            and resolved_inventory == prior_inventory
            or prior_was_absent
            and not resolved_exists
        ):
            native_applied = False
        else:
            raise DeploymentError("native recovery outcome unknown")
        if native_applied:
            native_restored = _restore_native_skill_mutation(recovery_mutation)
    _compensate(
        layout,
        matrix,
        operation="recover",
        task_identity=task_identity,
        task_protocol=protocol,
        task_snapshot=task_snapshot,
        old_raw=old_raw,
        switched_revision=new_revision,
        switched_hash=switched_hash,
    )
    if not native_restored:
        raise DeploymentError("deployment recovery failed")
    if recovery_mutation is not None and not native_applied:
        _discard_native_skill_mutation(recovery_mutation)
    return {"platform": "zcode", "operation": "recover", "phase": "compensated"}


def _default_windows_task_runner(
    operation: str, name: str, payload: object | None
) -> object:
    if (
        os.name != "nt"
        or not name.startswith("zcode.")
        or any(char in name for char in "\\/\r\n")
    ):
        raise DeploymentError("Windows task identity invalid")

    def run(arguments: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["schtasks.exe", *arguments],
            check=False,
            capture_output=True,
            text=True,
            shell=False,
        )

    def is_not_found(result: subprocess.CompletedProcess[str]) -> bool:
        message = (result.stdout + "\n" + result.stderr).casefold()
        return result.returncode == 1 and any(
            marker in message
            for marker in ("cannot find", "not exist", "找不到", "不存在", "未找到")
        )

    if operation == "snapshot":
        result = run(["/Query", "/TN", name, "/XML"])
        if is_not_found(result):
            return None
        if result.returncode != 0 or not result.stdout.strip():
            raise DeploymentError("Windows task snapshot failed")
        return {"xml": result.stdout}
    if operation not in {"apply", "restore"}:
        raise DeploymentError("Windows task operation invalid")
    if operation == "restore" and payload is None:
        result = run(["/Delete", "/TN", name, "/F"])
        if result.returncode != 0 and not is_not_found(result):
            raise DeploymentError("Windows task restore failed")
        return None
    xml = payload.get("xml") if isinstance(payload, Mapping) else None
    if not isinstance(xml, str) or not xml.strip():
        raise DeploymentError("Windows task XML invalid")
    descriptor, temporary = tempfile.mkstemp(prefix="zcode-task-", suffix=".xml")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-16", newline="") as stream:
            stream.write(xml)
        result = run(["/Create", "/TN", name, "/XML", temporary, "/F"])
        if result.returncode != 0:
            raise DeploymentError("Windows task apply failed")
        verified = run(["/Query", "/TN", name, "/XML"])
        if verified.returncode != 0 or not verified.stdout.strip():
            raise DeploymentError("Windows task verification failed")
        try:
            if ET.canonicalize(xml) != ET.canonicalize(verified.stdout):
                raise DeploymentError("Windows task verification mismatch")
        except ET.ParseError as exc:
            raise DeploymentError("Windows task XML invalid") from exc
    finally:
        try:
            os.unlink(temporary)
        except OSError:
            pass
    return payload


def _load_json(path: Path) -> tuple[dict[str, Any], bytes]:
    raw = path.read_bytes()
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise DeploymentError("JSON object required")
    return value, raw


def _authorized_execute(
    path: Path | None,
    *,
    operation: str,
    root: Path,
    evidence_raw: bytes,
    inputs: Mapping[str, Any],
) -> bool:
    if path is None:
        raise DeploymentError("explicit execution authorization required")
    authorization, _ = _load_json(path)
    expected = {
        "schema": 1,
        "platform": "zcode",
        "operation": operation,
        "deployment_root": str(root),
        "resolver_evidence_sha256": hashlib.sha256(evidence_raw).hexdigest(),
        "inputs": dict(inputs),
        "approved": True,
    }
    if authorization != expected:
        raise DeploymentError("execution authorization invalid")
    return True


def _load_capability_matrix(path: Path) -> identity.CapabilityMatrix:
    value, _ = _load_json(path)
    operating_system = value.get("operating_system")
    checks_raw = value.get("checks")
    if set(value) != {"operating_system", "checks"} or not isinstance(
        checks_raw, Mapping
    ):
        raise DeploymentError("capability matrix invalid")
    checks = {}
    for name, item in checks_raw.items():
        if not isinstance(item, Mapping) or set(item) != {"status", "evidence"}:
            raise DeploymentError("capability matrix invalid")
        evidence_raw = item["evidence"]
        evidence = (
            None
            if evidence_raw is None
            else identity.CapabilityEvidence(**dict(evidence_raw))
        )
        checks[name] = identity.CapabilityCheck(item["status"], evidence)
    return identity.CapabilityMatrix(operating_system, checks)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Explicit ZCode-only deployment")
    parser.add_argument(
        "operation", choices=("prepare", "install", "activate", "rollback", "recover")
    )
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--site-url", required=True)
    parser.add_argument("--schema", default="activation-v1")
    parser.add_argument("--resolver-evidence", required=True, type=Path)
    parser.add_argument(
        "--codex-shared-root", type=Path, default=DEFAULT_CODEX_SHARED_ROOT
    )
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--authorization", type=Path)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--archive-sha256")
    parser.add_argument("--release-id")
    parser.add_argument("--tree-sha256")
    parser.add_argument("--variant", choices=("native", "generic"))
    parser.add_argument("--revision", type=int)
    parser.add_argument("--expected-revision", type=int)
    parser.add_argument("--expected-raw-sha256")
    parser.add_argument("--backup", type=Path)
    parser.add_argument("--capability-matrix", type=Path)
    parser.add_argument("--task-identity", type=Path)
    args = parser.parse_args(argv)
    try:
        evidence, evidence_raw = _load_json(args.resolver_evidence)
        root = args.root.resolve()
        if args.operation in {"activate", "rollback", "recover"}:
            raise DeploymentError("live activation CLI is disabled")
        site = identity.parse_site_identity(args.site_url, platform="zcode")
        namespace = identity.derive_consumer_namespaces(site, args.schema)["pointer"]
        matrix = None
        task_identity = None
        task_protocol = None
        task_identity_raw = None
        if args.operation == "install" and (
            args.archive is None
            or args.archive_sha256 is None
            or args.release_id is None
            or args.tree_sha256 is None
            or args.variant is None
            or args.revision is None
        ):
            raise DeploymentError("install arguments incomplete")
        if args.operation == "install":
            archive_raw = args.archive.read_bytes()
            archive_manifest, _ = packaging.audit_zip(archive_raw, args.archive_sha256)
            if (
                archive_manifest["tree_sha256"] != args.tree_sha256
                or archive_manifest["variant"] != args.variant
            ):
                raise DeploymentError("install archive identity mismatch")
        if args.operation in {"activate", "rollback", "recover"}:
            if args.capability_matrix is None:
                raise DeploymentError("activation arguments incomplete")
            if args.operation in {"activate", "rollback"} and (
                args.expected_revision is None or args.expected_raw_sha256 is None
            ):
                raise DeploymentError("activation arguments incomplete")
            matrix = _load_capability_matrix(args.capability_matrix)
            if args.task_identity is not None:
                task_identity, task_identity_raw = _load_json(args.task_identity)
                task_protocol = windows_scheduled_task_protocol(
                    _default_windows_task_runner
                )
        if args.operation == "activate" and (
            args.release_id is None or args.tree_sha256 is None or args.variant is None
        ):
            raise DeploymentError("activate arguments incomplete")
        if args.operation == "activate" and args.variant != "native":
            raise DeploymentError("only native releases may be activated")
        if args.operation == "rollback" and args.backup is None:
            raise DeploymentError("rollback arguments incomplete")
        inputs: dict[str, Any] = {
            "codex_shared_root": str(args.codex_shared_root.resolve()),
            "schema": args.schema,
            "site_url": args.site_url,
        }
        if args.operation == "install":
            inputs.update(
                {
                    "archive_path": str(args.archive.resolve()),
                    "archive_sha256": args.archive_sha256,
                    "release_id": args.release_id,
                    "revision": args.revision,
                    "tree_sha256": args.tree_sha256,
                    "variant": args.variant,
                }
            )
        elif args.operation in {"activate", "rollback", "recover"}:
            matrix_raw = args.capability_matrix.read_bytes()
            inputs.update(
                {
                    "capability_matrix_path": str(args.capability_matrix.resolve()),
                    "capability_matrix_sha256": hashlib.sha256(matrix_raw).hexdigest(),
                    "expected_raw_sha256": args.expected_raw_sha256,
                    "expected_revision": args.expected_revision,
                    "task_identity_path": (
                        str(args.task_identity.resolve())
                        if args.task_identity is not None
                        else None
                    ),
                    "task_identity_sha256": (
                        hashlib.sha256(task_identity_raw).hexdigest()
                        if task_identity_raw is not None
                        else None
                    ),
                }
            )
            if args.operation == "activate":
                inputs.update(
                    {
                        "release_id": args.release_id,
                        "tree_sha256": args.tree_sha256,
                        "variant": args.variant,
                    }
                )
            elif args.operation == "rollback":
                backup_raw = args.backup.read_bytes()
                inputs.update(
                    {
                        "backup_path": str(args.backup.resolve()),
                        "backup_sha256": hashlib.sha256(backup_raw).hexdigest(),
                    }
                )
            else:
                journal_path = (
                    root
                    / "platform=zcode"
                    / f"schema={namespace.schema}"
                    / f"site={namespace.site_key}"
                    / "pointer"
                    / "deployment-journal.json"
                )
                journal_raw = journal_path.read_bytes()
                inputs.update(
                    {
                        "deployment_journal_path": str(journal_path),
                        "deployment_journal_sha256": hashlib.sha256(
                            journal_raw
                        ).hexdigest(),
                    }
                )
        execute = False
        if args.execute:
            execute = _authorized_execute(
                args.authorization,
                operation=args.operation,
                root=root,
                evidence_raw=evidence_raw,
                inputs=inputs,
            )
        layout = prepare_layout(
            root,
            namespace,
            codex_shared_root=args.codex_shared_root,
            resolver_evidence=evidence,
            execute=execute,
        )
        if args.operation == "prepare":
            result: object = layout
        elif not execute:
            result = {
                "platform": "zcode",
                "operation": args.operation,
                "would_execute": True,
                "release_id": args.release_id,
            }
        else:
            if not isinstance(layout, activation.ActivationLayout):
                raise DeploymentError("activation layout unavailable")
            canonical = layout
            if args.operation == "install":
                result = install_without_switch(
                    args.archive,
                    args.archive_sha256,
                    canonical,
                    release_id=args.release_id,
                    revision=args.revision,
                    execute=execute,
                    codex_shared_root=args.codex_shared_root,
                    resolver_evidence=evidence,
                )
            else:
                if matrix is None:
                    raise DeploymentError("capability matrix unavailable")
                if args.operation == "activate":
                    installed = InstalledRelease(
                        args.release_id,
                        args.tree_sha256,
                        args.variant,
                        canonical.releases / args.release_id,
                    )
                    result = activate_installed(
                        canonical,
                        matrix,
                        installed,
                        expected_revision=args.expected_revision,
                        expected_raw_sha256=args.expected_raw_sha256,
                        execute=execute,
                        task_identity=task_identity,
                        task_protocol=task_protocol,
                        codex_shared_root=args.codex_shared_root,
                        resolver_evidence=evidence,
                    )
                elif args.operation == "rollback":
                    result = rollback(
                        canonical,
                        matrix,
                        backup_path=args.backup,
                        expected_revision=args.expected_revision,
                        expected_raw_sha256=args.expected_raw_sha256,
                        execute=execute,
                        task_identity=task_identity,
                        task_protocol=task_protocol,
                        codex_shared_root=args.codex_shared_root,
                        resolver_evidence=evidence,
                    )
                else:
                    result = recover_deployment(
                        canonical,
                        matrix,
                        execute=execute,
                        task_identity=task_identity,
                        task_protocol=task_protocol,
                        codex_shared_root=args.codex_shared_root,
                        resolver_evidence=evidence,
                    )
        if isinstance(result, activation.ActivationLayout):
            result = {
                "platform": "zcode",
                "operation": "prepare",
                "root": str(result.root),
            }
        elif isinstance(result, InstalledRelease):
            result = {
                "platform": "zcode",
                "operation": "install",
                "release_id": result.release_id,
                "tree_sha256": result.tree_sha256,
                "variant": result.variant,
                "directory": str(result.directory),
            }
        print(json.dumps({"ok": True, "result": result}, sort_keys=True, default=str))
        return 0
    except (DeploymentError, OSError, TypeError, ValueError, json.JSONDecodeError):
        print(
            json.dumps(
                {"ok": False, "error": "zcode deployment rejected"}, sort_keys=True
            )
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
