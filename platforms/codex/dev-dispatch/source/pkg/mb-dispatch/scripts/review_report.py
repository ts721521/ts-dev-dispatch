"""Shared strict recognition for T3 review report comment headers."""
from __future__ import annotations

import re

from codex_runtime import MODELS

T3_REPORT_HEAD = "### T3 预审报告"
_MODEL_ALTERNATION = "|".join(re.escape(model) for model in MODELS)
_FALLBACK_HEAD_RE = re.compile(rf"\[FALLBACK MODEL: (?:{_MODEL_ALTERNATION})\]")


def is_review_report(body: object) -> bool:
    """Accept the legacy title or a supported-model fallback marker plus title."""
    if not isinstance(body, str):
        return False
    lines = body.splitlines()
    if not lines:
        return False
    if lines[0].startswith(T3_REPORT_HEAD):
        return True
    return bool(
        len(lines) >= 2
        and _FALLBACK_HEAD_RE.fullmatch(lines[0])
        and lines[1] == T3_REPORT_HEAD
    )
