"""Shared strict recognition for T3 review report comment headers."""
from __future__ import annotations

import re

import codex_runtime

T3_REPORT_HEAD = "### T3 预审报告"
_FALLBACK_HEAD_RE = re.compile(r"\[FALLBACK MODEL: (?P<model>[A-Za-z0-9][A-Za-z0-9._:/+-]{0,127})\]")


def is_review_report(body: object) -> bool:
    """Accept the legacy title or a supported-model fallback marker plus title."""
    if not isinstance(body, str):
        return False
    lines = body.splitlines()
    if not lines:
        return False
    if lines[0].startswith(T3_REPORT_HEAD):
        return True
    if len(lines) < 2 or lines[1] != T3_REPORT_HEAD:
        return False
    match = _FALLBACK_HEAD_RE.fullmatch(lines[0])
    return bool(match and codex_runtime.is_supported_model(match.group("model")))
