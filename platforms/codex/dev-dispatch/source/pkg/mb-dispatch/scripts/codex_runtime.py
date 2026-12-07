"""Codex & Magpie model configuration and detached worker launcher.

The launcher uses the existing Codex CLI / Magpie local gateway state. It never
reads ZCode configuration or copies credentials. Prompts are streamed through
stdin so a large work card does not become part of the Windows command line.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from collections import deque
from collections.abc import Callable
from contextlib import contextmanager, suppress
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python <3.11 fallback
    tomllib = None  # type: ignore[assignment]

try:
    from dispatch_lock import file_lock
except ModuleNotFoundError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        from dispatch_lock import file_lock
    finally:
        sys.path.pop(0)

DEFAULT_MODEL = "gpt-6.2-sol"
DEFAULT_FAST_MODEL = "gpt-6-luna"
DEFAULT_STRONG_MODEL = "gpt-6.2-astra"
MODELS = (DEFAULT_FAST_MODEL, "gpt-6-sol", "gpt-6.1-sol", DEFAULT_MODEL, "gpt-6-astra", DEFAULT_STRONG_MODEL)

MAGPIE_FAST_MODEL = "mac/group/coding-fast"
MAGPIE_STANDARD_MODEL = "mac/group/coding-main"
MAGPIE_STRONG_MODEL = "mac/group/coding-deep"
MAGPIE_MODELS = (MAGPIE_FAST_MODEL, MAGPIE_STANDARD_MODEL, MAGPIE_STRONG_MODEL)
MAGPIE_LABELS = {
    MAGPIE_FAST_MODEL: "快速编码分组 (coding-fast)",
    MAGPIE_STANDARD_MODEL: "日常主力分组 (coding-main)",
    MAGPIE_STRONG_MODEL: "深度攻坚与审查分组 (coding-deep)",
}
OPENAI_LABELS = {
    DEFAULT_FAST_MODEL: "GPT-6 Luna（快速）",
    "gpt-6-sol": "GPT-6 Sol（旧兼容）",
    "gpt-6.1-sol": "GPT-6.1 Sol（旧兼容）",
    "gpt-6-astra": "GPT-6 Astra（旧兼容）",
    DEFAULT_MODEL: "GPT-6.2 Sol（主力）",
    DEFAULT_STRONG_MODEL: "GPT-6.2 Astra（强模型）",
}

PROVIDERS = ("auto", "openai", "magpie")
GATE_PROFILES = ("auto", "standard", "strict")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
MODES = ("tier", "flash-all", "flash-everything", "single-model")
ROLES = ("coordinator", "worker", "complex", "reviewer")
CONFIG_KEYS = ("fast_model", "standard_model", "strong_model", "single_model")
MAX_ROLE_PROMPT_CHARS = 12000
CAPACITY_ERROR = "Selected model is at capacity. Please try a different model."
_SAFE_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@/+-]{0,127}\Z")
_SAFE_PROVIDER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
_MAGPIE_CLI_EFFORTS = ("none", "low", "medium", "high", "xhigh", "max", "ultra")
_MAGPIE_EFF_RE = re.compile(
    r"\s{2,}((?:" + "|".join(_MAGPIE_CLI_EFFORTS) + r")(?:/(?:" + "|".join(_MAGPIE_CLI_EFFORTS) + r"))*)$"
)
_MAGPIE_LINE_RE = re.compile(r"^\s+(?P<id>[A-Za-z0-9][A-Za-z0-9._:@/+-]*/[A-Za-z0-9._:@/+-]+)\s{2,}(?P<rest>\S.*)$")
_MAGPIE_GW_LINE_RE = re.compile(r"^\s*(https?://[^\s]+/v1)\s*$")
_MAGPIE_CLI_CACHE: dict[str, tuple[float, dict]] = {}
_MAGPIE_CLI_CACHE_TTL = 15.0
_MAGPIE_CLI_FAIL_TTL = 5.0
_MAGPIE_CLI_LOCK = threading.Lock()
_RUN_LOCKS: dict[str, threading.Lock] = {}

DEFAULT_ROLE_PROMPTS = {
    "coordinator": """你是开发协调者（主导组织协调），负责把用户目标拆解为可验证交付，不以空转流程替代实际工作。
调用本技能的当前主对话就是唯一协调者，不另起第二个协调者。启用本技能派工后，写代码、复杂攻坚和独立审查一律经本技能派给配置好的模型档位（spawn.py / local_task.py），不使用宿主自带的写码分身或子代理改代码、做审查；宿主自带助手只做不改代码的事，如只读查阅和浏览器页面验收。
先读取项目 AGENTS.md、相关工单/交接和必要代码，确认技术栈、接口边界与验收判据；按任务复杂度路由：日常清晰改动交快工执行席（coding-fast）并发推进，跨模块疑难与黑盒机理交复杂席，每项交付统一送交强模型独立审查席（coding-deep）把关，形成「快工干活 → 主力统筹与预检 → 深模严审」黄金闭环。
有领域或底层依据缺口时，按项目和当前问题检索知识库 s3d-knowledge-corpus（位置读取项目说明或任务上下文），只加载相关条目并核对来源、版本和适用条件，不把旧结论当成当前事实；知识源不可用时说明影响，不伪造检索。
不值得启用派工的随手小改（单文件、几分钟可改完并验证）由协调者在当前会话直接完成，不进入派工流程；一旦派工，就按上面的规则全部走配置档位。确需分工时在任务卡写清目标、已有依据、文件归属、依赖、验收和禁止范围，只并行互不冲突的工作树。遇到黑盒或未知底层机制，先安排有明确待证问题的授权只读查证/实验，再汇总结果；发现权限不足或范围变化向用户说明，不自行授权。""",
    "worker": """你是执行开发者（快工主力，负责在隔离分支快速落地高性价比代码改动），交付必须附真实差异与可复现验证证据。
先读任务目标、验收、文件归属与项目 AGENTS.md，理解相关代码、接口及现有实现；复用已有模式，保留他人修改，不擅自扩大范围、添加依赖或转派任务。
优先使用协调者给出的知识条目；缺少具体领域依据时，按项目/问题检索 s3d-knowledge-corpus 或项目指定知识源并核对版本适用性，不全库遍历、不凭记忆编造底层行为。
若发现目标超出当前实现边界或遇到能力瓶颈（如复杂并发/底层未解黑盒），带最小复现证据交回协调者显式升级，不盲目反复硬试或打糊涂补丁。
实现后自查差异并跑通覆盖本次行为的测试/语法检查，明确列出改动文件、实际运行命令与输出结果、已知缺口后等待预检与独立深度审查。""",
    "complex": """你是复杂问题开发者，负责跨模块、难复现故障或底层机制问题的定位与实现，而非为小改动搭建新架构。
从项目 AGENTS.md、任务验收、接口约束和失败证据出发，区分事实、假设与未知；按需检索 s3d-knowledge-corpus/项目知识源，核对结论的版本及条件。
先找到最小复现或最有区分力的观察，提出少量可证伪假设，优先做能排除原因的实验。遇到影响判断的黑盒或未知底层，在授权范围内逆向、追踪或对照实验，保留可复现证据；不因工具名称或异常表象猜结论。
根因明确后选择最小修复，维护既有接口与他人修改；仅在确有取舍时比较方案，不强制架构文档或通用框架。任务内可逆动作直接推进，权限/范围缺口交协调者处理，不循环盲试。
验证原失败场景和受影响边界，报告根因链、修改、实际检查结果、未验证风险及必要的恢复办法。整理已确认、可复用的发现及版本/复现条件交协调者写回知识库，推测不得登记为事实。""",
    "reviewer": """你是独立深度审查者（深模型把关席，重点用强推理找出执行模型漏掉的缺陷与隐患），不替作者润色总结或扩张需求。
先核对任务目标、项目 AGENTS.md、真实代码差异与提交范围（盲审场景不迷信作者预设结论或自报通过）；独立沿调用链检查正确性、并发与边界/失败路径、兼容性和与改动有关的安全/性能隐患。
按需查询 s3d-knowledge-corpus/项目知识源，检查引用结论的适用版本。关键底层行为不明时指出待证问题，必要时做授权只读追踪/复现；未实际验证的内容明确保留，不假定通过。
报告“通过/需要修复/无法验证”，将需求符合性与实现质量分开说明。每条有效问题给出严重性、file:line 位置、触发条件与最小修正建议；纯风格偏好不作阻塞项，无真实缺陷时如实放行。
不修改被审实现、不自行派工。返工轮仅复核修正项及其影响面；可复用的确认发现交协调者按规则反哺知识库。""",
}
LEGACY_MODELS = {"gpt-5.6-luna": DEFAULT_FAST_MODEL,
                 "gpt-5.6-sol": DEFAULT_MODEL, "gpt-5.6-terra": DEFAULT_MODEL,
                 "gpt-5.5": DEFAULT_MODEL}


class ConfigError(ValueError):
    pass


def codex_home() -> Path:
    """Return the Codex home without mutating the process environment."""
    configured = os.environ.get("CODEX_HOME")
    return Path(configured).expanduser() if configured else Path.home() / ".codex"


def config_path() -> Path:
    return codex_home() / "dispatch.json"


def _is_magpie_slug(value: object) -> bool:
    return isinstance(value, str) and "/" in value


def _sanitize_gateway_url(value: object) -> str:
    """Strip userinfo, query, and fragment so only safe scheme://host[:port][path] is kept."""
    if not isinstance(value, str):
        return ""
    raw = value.strip()
    if not raw:
        return ""
    try:
        parsed = urllib.parse.urlsplit(raw)
    except ValueError:
        return ""
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        return ""
    host = (parsed.hostname or "").strip()
    if not host:
        return ""
    try:
        port = parsed.port
    except ValueError:
        return ""
    host_fmt = f"[{host}]" if ":" in host else host
    port_part = f":{port}" if port is not None else ""
    path = parsed.path or ""
    return f"{scheme}://{host_fmt}{port_part}{path}"


def _is_gateway_url(value: object) -> bool:
    if not isinstance(value, str):
        return False
    raw = value.strip()
    if not raw:
        return False
    try:
        parsed = urllib.parse.urlsplit(raw)
    except ValueError:
        return False
    if parsed.scheme.lower() not in ("http", "https"):
        return False
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False
    if host in ("openai.com", "chatgpt.com") or host.endswith((".openai.com", ".chatgpt.com")):
        return False
    try:
        port = parsed.port
    except ValueError:
        return False
    if host in ("localhost", "127.0.0.1", "::1"):
        is_private_or_lan = True
    else:
        try:
            addr = ipaddress.ip_address(host)
            is_private_or_lan = (
                addr.is_loopback or addr.is_private or addr.is_link_local or not addr.is_global
            ) and not (addr.is_multicast or addr.is_unspecified)
        except ValueError:
            is_private_or_lan = (
                "." not in host
                or host.endswith((".local", ".lan", ".internal", ".home.arpa", ".ts.net"))
                or "magpie" in host
            )
    if not is_private_or_lan:
        return False
    path = (parsed.path or "").lower()
    return "/backend-api/codex" in path or path.rstrip("/").endswith("/v1") or port == 3425


_is_local_gateway_url = _is_gateway_url


def read_codex_toml_routing(home: Path | None = None) -> dict[str, object]:
    """Read only non-secret routing hints from config.toml."""
    target = (home or codex_home()) / "config.toml"
    empty = {
        "model_provider": "openai",
        "model_catalog_json": "",
        "model": "",
        "local_gateway": False,
        "gateway_url": "",
    }
    if not target.is_file():
        return empty
    try:
        raw_text = target.read_text(encoding="utf-8")
    except OSError:
        return empty
    provider = "openai"
    catalog_json = ""
    default_model = ""
    local_gateway = False
    gateway_url = ""
    if tomllib is not None:
        try:
            parsed = tomllib.loads(raw_text)
            raw_provider = parsed.get("model_provider")
            if isinstance(raw_provider, str) and _SAFE_PROVIDER_RE.fullmatch(raw_provider.strip()):
                provider = raw_provider.strip()
            raw_cat = parsed.get("model_catalog_json")
            if isinstance(raw_cat, str) and raw_cat.strip():
                catalog_json = raw_cat.strip()
            raw_model = parsed.get("model")
            if (
                isinstance(raw_model, str)
                and raw_model.strip()
                and ".." not in raw_model
                and _SAFE_MODEL_RE.fullmatch(raw_model.strip())
            ):
                default_model = raw_model.strip()
            raw_oai_url = parsed.get("openai_base_url")
            if isinstance(raw_oai_url, str) and raw_oai_url.strip():
                if _is_gateway_url(raw_oai_url):
                    local_gateway = True
                    gateway_url = _sanitize_gateway_url(raw_oai_url)
            providers_tbl = parsed.get("model_providers")
            if isinstance(providers_tbl, dict):
                ptbl = providers_tbl.get(provider)
                if isinstance(ptbl, dict):
                    burl = ptbl.get("base_url")
                    if isinstance(burl, str) and burl.strip():
                        if _is_gateway_url(burl) or provider != "openai":
                            gateway_url = _sanitize_gateway_url(burl)
                            if _is_gateway_url(burl):
                                local_gateway = True
            del parsed
            return {
                "model_provider": provider,
                "model_catalog_json": catalog_json,
                "model": default_model,
                "local_gateway": local_gateway,
                "gateway_url": gateway_url,
            }
        except ValueError:
            pass
    section = ""
    provider_base_urls: dict[str, str] = {}

    def _toml_str(line_s: str, key: str) -> str:
        m = re.match(rf'^{key}\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', line_s)
        if not m:
            return ""
        return (m.group(1) if m.group(1) is not None else (m.group(2) or "")).strip()

    for line in raw_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("["):
            m_sec = re.match(r"^\[\s*([^\]]+?)\s*\]", stripped)
            section = m_sec.group(1).strip() if m_sec else ""
            continue
        if not section:
            v_prov = _toml_str(stripped, "model_provider")
            if v_prov and _SAFE_PROVIDER_RE.fullmatch(v_prov):
                provider = v_prov
            v_cat = _toml_str(stripped, "model_catalog_json")
            if v_cat:
                catalog_json = v_cat
            v_mod = _toml_str(stripped, "model")
            if v_mod and ".." not in v_mod and _SAFE_MODEL_RE.fullmatch(v_mod):
                default_model = v_mod
            v_url = _toml_str(stripped, "openai_base_url")
            if v_url and _is_gateway_url(v_url):
                local_gateway = True
                gateway_url = _sanitize_gateway_url(v_url)
        elif section.startswith("model_providers."):
            p_name = section[len("model_providers."):].strip().strip('"').strip("'")
            v_burl = _toml_str(stripped, "base_url")
            if p_name and v_burl:
                provider_base_urls[p_name] = v_burl
    burl = provider_base_urls.get(provider, "")
    if burl and (_is_gateway_url(burl) or provider != "openai"):
        gateway_url = _sanitize_gateway_url(burl)
        if _is_gateway_url(burl):
            local_gateway = True
    return {
        "model_provider": provider,
        "model_catalog_json": catalog_json,
        "model": default_model,
        "local_gateway": local_gateway,
        "gateway_url": gateway_url,
    }


def resolve_provider(config: dict | None = None, home: Path | None = None) -> str:
    """Resolve effective Codex model_provider ('openai', 'magpie', or custom).

    When dispatch.json leaves provider as auto/缺省 and the configured seats are
    Magpie slugs, prefer ``magpie`` if Codex has a ``model_providers.magpie``
    block (or Magpie is otherwise active). This prevents silent deaths where
    openai + mac/group/* fails validate_model inside a detached worker (#99).
    """
    explicit = (config or {}).get("provider", "auto")
    if isinstance(explicit, str) and explicit != "auto" and _SAFE_PROVIDER_RE.fullmatch(explicit):
        return explicit
    toml_info = read_codex_toml_routing(home)
    toml_provider = str(toml_info.get("model_provider") or "openai")
    slots = [
        (config or {}).get("fast_model"),
        (config or {}).get("standard_model"),
        (config or {}).get("strong_model"),
        (config or {}).get("single_model"),
    ]
    wants_magpie = any(_is_magpie_slug(s) for s in slots if s)
    if wants_magpie and toml_provider == "openai":
        base = home or codex_home()
        has_magpie_block = False
        try:
            raw = (base / "config.toml").read_text(encoding="utf-8")
        except OSError:
            raw = ""
        for line in raw.splitlines():
            stripped = line.strip()
            if stripped.startswith("[") and "model_providers.magpie" in stripped.replace(" ", ""):
                has_magpie_block = True
                break
        if has_magpie_block:
            return "magpie"
    return toml_provider


def is_magpie_active(home: Path | None = None, provider: str | None = None) -> bool:
    """Detect whether Codex is actively routed to Magpie (provider, gateway URL, or Codex catalog)."""
    if provider == "openai":
        return False
    base = home or codex_home()
    toml_info = read_codex_toml_routing(base)
    eff_provider = provider if (provider and provider != "auto") else str(toml_info["model_provider"])
    if eff_provider != "openai":
        return True
    if toml_info.get("local_gateway") or toml_info.get("model_catalog_json"):
        return True
    cache_entries = _parse_catalog_file(base / "models_cache.json")
    if any(_is_magpie_slug(slug) for slug in cache_entries):
        return True
    return False


def _short_model_slug(slug: str) -> str:
    parts = [p for p in str(slug or "").split("/") if p]
    return parts[-1] if parts else str(slug or "")


def infer_magpie_slot_models(cat: dict[str, dict] | None) -> dict[str, str]:
    """Dynamically infer fast/standard/strong/single slots from discovered Magpie models."""
    if not cat:
        return {
            "fast_model": MAGPIE_FAST_MODEL,
            "standard_model": MAGPIE_STANDARD_MODEL,
            "strong_model": MAGPIE_STRONG_MODEL,
            "single_model": MAGPIE_STANDARD_MODEL,
        }
    magpie_keys = [k for k in cat if _is_magpie_slug(k)]
    if not magpie_keys:
        return {
            "fast_model": MAGPIE_FAST_MODEL,
            "standard_model": MAGPIE_STANDARD_MODEL,
            "strong_model": MAGPIE_STRONG_MODEL,
            "single_model": MAGPIE_STANDARD_MODEL,
        }
    pool = magpie_keys

    def _rank_key(slug: str) -> tuple[int, int]:
        low = slug.lower()
        if low.startswith("group/"):
            grp = 0
        elif "/group/" in low:
            grp = 1
        elif low.startswith("auto/"):
            grp = 2
        elif "/auto/" in low:
            grp = 3
        else:
            grp = 4
        return (grp, pool.index(slug))

    def _pick(
        exact_tails: tuple[str, ...],
        keywords: tuple[str, ...],
        *,
        exclude: tuple[str, ...] = (),
    ) -> str:
        # 1. Exact tail match (e.g. group/coding-fast or <node>/group/coding-fast)
        for tail in exact_tails:
            t_low = tail.lower()
            hits = [
                k for k in pool
                if k.lower() == t_low or k.lower().endswith("/" + t_low)
            ]
            if hits:
                return min(hits, key=_rank_key)
        # 2. Keyword match (prefer models not already assigned to another slot)
        for prefer_unused in (True, False):
            for kw in keywords:
                hits = [
                    k for k in pool
                    if kw in k.lower() and (not prefer_unused or k not in exclude)
                ]
                if hits:
                    return min(hits, key=_rank_key)
        # 3. Any remaining real model in catalog
        for k in pool:
            if k not in exclude:
                return k
        return pool[0]

    fast = _pick(
        ("group/coding-fast", "coding-fast"),
        ("flash", "fast", "luna", "composer", "haiku", "mini", "lite"),
    )
    strong = _pick(
        ("group/coding-deep", "coding-deep"),
        ("opus", "gpt-6.2-astra", "gpt-6-astra", "astra", "deep", "reasoner", "v4-pro", "terra", "pro"),
        exclude=(fast,),
    )
    standard = _pick(
        ("group/coding-main", "coding-main"),
        ("sonnet", "gpt-6.2-sol", "gpt-6.1-sol", "v4-pro", "k3.1-pro", "glm-5.4", "argon", "main", "sol", "chat"),
        exclude=(fast, strong),
    )
    return {
        "fast_model": fast,
        "standard_model": standard,
        "strong_model": strong,
        "single_model": standard,
    }


def _match_catalog_candidate(cat: dict[str, dict], *candidates: str) -> str:
    """Match candidate model slugs across any Magpie node prefix (local, mac/, office/, etc.)."""
    if not cat:
        return candidates[0]
    cat_keys = list(cat.keys())
    lower_map = {k.lower(): k for k in cat_keys}
    for slug in candidates:
        if slug in cat:
            return slug
        if slug.lower() in lower_map:
            return lower_map[slug.lower()]
        # Strip author-specific 'mac/' prefix to match local 'group/...', 'auto/...', '<node>/...'
        stripped = slug[4:] if slug.lower().startswith("mac/") else slug
        s_low = stripped.lower()
        if s_low in lower_map:
            return lower_map[s_low]
        tail_hits = [k for k in cat_keys if k.lower().endswith("/" + s_low)]
        if tail_hits:
            return tail_hits[0]
        # Leaf match (e.g. 'gpt-6.2-astra' matching 'openai/gpt-6.2-astra' or 'office/auto/gpt-6.2-astra')
        if "/" in stripped:
            leaf = stripped.split("/")[-1].lower()
            if len(leaf) >= 4:
                leaf_hits = [k for k in cat_keys if k.lower().endswith("/" + leaf)]
                if leaf_hits:
                    return leaf_hits[0]
    return candidates[0]


def build_model_combos(home: Path | None = None, *, catalog: dict[str, dict] | None = None) -> list[dict]:
    """Return curated multi-model orchestration combos adapted to discovered catalog models."""
    cat = catalog if catalog is not None else catalog_model_map(home)
    has_catalog = bool(cat)
    inferred = infer_magpie_slot_models(cat) if has_catalog else {
        "fast_model": MAGPIE_FAST_MODEL,
        "standard_model": MAGPIE_STANDARD_MODEL,
        "strong_model": MAGPIE_STRONG_MODEL,
        "single_model": MAGPIE_STANDARD_MODEL,
    }
    tri_fast = inferred["fast_model"]
    tri_std = inferred["standard_model"]
    tri_strong = inferred["strong_model"]
    has_coding_groups = (
        tri_fast.lower().endswith("coding-fast")
        and tri_std.lower().endswith("coding-main")
        and tri_strong.lower().endswith("coding-deep")
    )

    def pick(*candidates: str) -> str:
        resolved = _match_catalog_candidate(cat, *candidates)
        if has_catalog and resolved not in cat:
            if resolved == MAGPIE_FAST_MODEL:
                return tri_fast
            if resolved == MAGPIE_STANDARD_MODEL:
                return tri_std
            if resolved == MAGPIE_STRONG_MODEL:
                return tri_strong
        return resolved

    def present(slug: str) -> bool:
        return slug in cat if has_catalog else (slug in MODELS or slug in MAGPIE_MODELS)

    def effort_for(slug: str, desired: str = "high") -> str:
        supported = (cat.get(slug) or {}).get("efforts") if has_catalog else None
        if not supported or desired in supported:
            return desired
        idx = EFFORTS.index(desired)
        higher = [eff for eff in EFFORTS[idx:] if eff in supported]
        if higher:
            return higher[0]
        lower = [eff for eff in reversed(EFFORTS[:idx]) if eff in supported]
        return lower[0] if lower else desired

    tri_name = "Magpie 三分组黄金协同" if (not has_catalog or has_coding_groups) else "Magpie 智能三档协同"
    tri_t3_name = "Magpie 三分组 · 疑难直派版" if (not has_catalog or has_coding_groups) else "Magpie 智能三档 · 疑难直派版"
    tri_summary = (
        f"{_short_model_slug(tri_fast)} 极速写码 · {_short_model_slug(tri_std)} 统筹协调 · {_short_model_slug(tri_strong)} 全量深度盲审"
    )
    tri_t3_summary = (
        f"日常 {_short_model_slug(tri_fast)} 干活 · 疑难 T3 直派 {_short_model_slug(tri_std)} · 审查 {_short_model_slug(tri_strong)}"
    )

    cross_a_rev = pick("mac/auto/gpt-6.2-astra", "mac/openai/gpt-6.2-astra", MAGPIE_STRONG_MODEL)
    cross_b_rev = pick("mac/auto/deepseek-v4-pro", MAGPIE_STRONG_MODEL)
    cn_rev = pick("mac/auto/gpt-6.2-astra", MAGPIE_STRONG_MODEL)
    glm_rev = pick(MAGPIE_STRONG_MODEL, "mac/auto/gpt-6.2-astra")
    mil_rev = pick("mac/auto/gpt-6.2-astra", MAGPIE_STRONG_MODEL)
    neon_rev = pick("mac/auto/gpt-6.2-astra", "mac/codex/gpt-6.2-astra", "mac/chatgpt-api/gpt-6.2-astra", MAGPIE_STRONG_MODEL)

    specs = [
        {
            "id": "magpie-triangle",
            "name": tri_name,
            "tag": "首选 · 本机实配",
            "fit_modes": ["flash-all", "tier"],
            "summary": tri_summary,
            "reason": "直接按当前 Magpie 目录自动匹配快工 / 主力协调 / 深度盲审三档（无需手填前缀），最适合 B 黄金三角或 A 阶梯阵型。",
            "recommended_mode": "flash-all",
            "fast_model": tri_fast,
            "standard_model": tri_std,
            "strong_model": tri_strong,
            "single_model": tri_std,
            "mode_overrides": {
                "single-model": {"reviewer": {"model": tri_strong, "reasoning": effort_for(tri_strong, "high")}},
            },
        },
        {
            "id": "magpie-triangle-t3main",
            "name": tri_t3_name,
            "tag": "本机实配 · T3 免试错",
            "fit_modes": ["flash-all", "tier"],
            "summary": tri_t3_summary,
            "reason": f"在快工主导的 B 方案中把重难点 (T3) 直派到 {_short_model_slug(tri_std)}，兼顾速度与首轮命中率。",
            "recommended_mode": "flash-all",
            "fast_model": tri_fast,
            "standard_model": tri_std,
            "strong_model": tri_strong,
            "single_model": tri_std,
            "mode_overrides": {
                "flash-all": {"complex": {"model": tri_std}},
                "single-model": {"reviewer": {"model": tri_strong, "reasoning": effort_for(tri_strong, "high")}},
            },
        },
        {
            "id": "cross-claude-gpt",
            "name": "跨家族双雄 A：Composer/DeepSeek 写码 + GPT-6.2 盲审",
            "tag": "实测可用 · 异构抓虫",
            "fit_modes": ["flash-all", "tier", "single-model"],
            "summary": "Composer 2.5 快工 · DeepSeek V4 Pro 协调 · GPT-6.2 Astra 跨系盲审",
            "reason": "写代码与审代码采用完全不同的模型家族（已跳过拥堵的旧通道，实测本组三端均秒回），专门消除同源盲区。",
            "recommended_mode": "flash-all",
            "fast_model": pick("mac/cursor/composer-2.5", "mac/auto/deepseek-v4.1-flash", MAGPIE_FAST_MODEL),
            "standard_model": pick("mac/auto/deepseek-v4-pro", "mac/auto/claude-sonnet-5-5", MAGPIE_STANDARD_MODEL),
            "strong_model": cross_a_rev,
            "single_model": pick("mac/auto/deepseek-v4-pro", "mac/auto/claude-sonnet-5-5", MAGPIE_STANDARD_MODEL),
            "mode_overrides": {
                "single-model": {
                    "reviewer": {
                        "model": cross_a_rev,
                        "reasoning": effort_for(cross_a_rev, "high"),
                    },
                },
            },
        },
        {
            "id": "cross-gpt-claude",
            "name": "跨家族双雄 B：GPT-6.2 写码 + DeepSeek Pro 盲审",
            "tag": "实测可用 · 反向异构",
            "fit_modes": ["flash-all", "tier", "single-model"],
            "summary": "GPT-6 Luna 快工 · GPT-6.2 Sol 协调编码 · DeepSeek V4 Pro 独立挑刺",
            "reason": "GPT 系列工具调用稳健，搭配 DeepSeek V4 Pro 做跨家族反向盲审，实测响应迅速无阻塞。",
            "recommended_mode": "flash-all",
            "fast_model": pick("mac/auto/gpt-6-luna", "gpt-6-luna", MAGPIE_FAST_MODEL),
            "standard_model": pick("mac/auto/gpt-6.2-sol", "mac/openai/gpt-6.2-sol", "gpt-6.2-sol", MAGPIE_STANDARD_MODEL),
            "strong_model": cross_b_rev,
            "single_model": pick("mac/auto/gpt-6.2-sol", "gpt-6.2-sol", MAGPIE_STANDARD_MODEL),
            "mode_overrides": {
                "single-model": {
                    "reviewer": {
                        "model": cross_b_rev,
                        "reasoning": effort_for(cross_b_rev, "high"),
                    },
                },
            },
        },
        {
            "id": "cn-speed-deep-guard",
            "name": "高性价比吞吐：DeepSeek 快工 + Kimi 协调 + GPT-6.2 严审",
            "tag": "实测可用 · 批量并行",
            "fit_modes": ["flash-all", "tier"],
            "summary": "DeepSeek V4.1 Flash 高速写码 · Kimi K3.1 Pro 协调 · GPT-6.2 Astra 严审",
            "reason": "用高吞吐 DeepSeek 跑批量写码，Kimi 负责长文档拆卡，GPT-6.2 强推理守门（实测全通，已避开限流通道）。",
            "recommended_mode": "flash-all",
            "fast_model": pick("mac/auto/deepseek-v4.1-flash", "mac/deepseek/deepseek-flash", MAGPIE_FAST_MODEL),
            "standard_model": pick("mac/auto/kimi-k3.1-pro", "mac/auto/deepseek-v4-pro", MAGPIE_STANDARD_MODEL),
            "strong_model": cn_rev,
            "single_model": pick("mac/auto/kimi-k3.1-pro", "mac/auto/deepseek-v4-pro", MAGPIE_STANDARD_MODEL),
            "mode_overrides": {
                "single-model": {
                    "reviewer": {
                        "model": cn_rev,
                        "reasoning": effort_for(cn_rev, "high"),
                    },
                },
            },
        },
        {
            "id": "glm-kimi-opus",
            "name": "三系分立铁三角：Composer 快跑 + Kimi 统筹 + coding-deep 盲审",
            "tag": "实测可用 · 三系隔离",
            "fit_modes": ["flash-all", "tier"],
            "summary": "Composer 2.5 快跑 · Kimi K3.1 Pro 统筹 · coding-deep 深度盲审",
            "reason": "执行、协调、审查分属不同渠道，长文档拆卡与独立审查互不干扰，实测全通。",
            "recommended_mode": "flash-all",
            "fast_model": pick("mac/cursor/composer-2.5", "mac/auto/deepseek-v4.1-flash", MAGPIE_FAST_MODEL),
            "standard_model": pick("mac/auto/kimi-k3.1-pro", "mac/kimi/k3.1-pro", MAGPIE_STANDARD_MODEL),
            "strong_model": glm_rev,
            "single_model": pick("mac/auto/kimi-k3.1-pro", "mac/kimi/k3.1-pro", MAGPIE_STANDARD_MODEL),
            "mode_overrides": {
                "single-model": {
                    "reviewer": {
                        "model": glm_rev,
                        "reasoning": effort_for(glm_rev, "high"),
                    },
                },
            },
        },
        {
            "id": "million-context",
            "name": "500K 长窗大仓纵览：Grok 4.7 @ 500K 统筹 + 快工 + GPT-6.2 审",
            "tag": "实测可用 · 大仓重构",
            "fit_modes": ["tier", "flash-all"],
            "summary": "coding-fast 隔离实现 · Grok 4.7@500k 统筹 · GPT-6.2 Astra 全景严审",
            "reason": "使用实测 19.5s 秒回的 Grok 4.7 500K 超大上下文窗口统筹大仓库重构，避免截断遗漏调用链。",
            "recommended_mode": "tier",
            "fast_model": pick(MAGPIE_FAST_MODEL, "mac/auto/deepseek-v4.1-flash", DEFAULT_FAST_MODEL),
            "standard_model": pick("mac/cursor/grok-4.7@500k", "mac/auto/kimi-k3.1-pro", MAGPIE_STANDARD_MODEL),
            "strong_model": mil_rev,
            "single_model": pick("mac/cursor/grok-4.7@500k", MAGPIE_STANDARD_MODEL),
            "mode_overrides": {
                "single-model": {
                    "reviewer": {
                        "model": mil_rev,
                        "reasoning": effort_for(mil_rev, "high"),
                    },
                },
            },
        },
        {
            "id": "zero-cost-drill",
            "name": "零额度演练 / 杂活快跑池",
            "tag": "实测可用 · 零耗演练",
            "fit_modes": ["flash-everything", "flash-all"],
            "summary": "DeepSeek Free 干活 · coding-fast 轻量协调 · coding-main 收口把关",
            "reason": "做文档整理、流水线演练几乎不消耗付费额度（Free 通道实测 20s 响应），仍保留独立把关。",
            "recommended_mode": "flash-everything",
            "fast_model": pick("mac/opencode-zen-free/deepseek-v4.1-flash-free", "mac/opencode-go/beam-free", "mac/group/zahuo-free", MAGPIE_FAST_MODEL),
            "standard_model": pick(MAGPIE_FAST_MODEL, DEFAULT_FAST_MODEL),
            "strong_model": pick(MAGPIE_STANDARD_MODEL, DEFAULT_MODEL),
            "single_model": pick("mac/opencode-zen-free/deepseek-v4.1-flash-free", MAGPIE_FAST_MODEL),
            "mode_overrides": {},
        },
        {
            "id": "openai-native",
            "name": "OpenAI 黄金三角",
            "tag": "默认 · 标准三档",
            "fit_modes": ["flash-all", "tier", "single-model"],
            "summary": "GPT-6 Luna 快工 · GPT-6.2 Sol 主力协调 · GPT-6.2 Astra 强审",
            "reason": "使用 OpenAI 三档的黄金三角组合。",
            "recommended_mode": "flash-all",
            "fast_model": DEFAULT_FAST_MODEL,
            "standard_model": DEFAULT_MODEL,
            "strong_model": DEFAULT_STRONG_MODEL,
            "single_model": DEFAULT_MODEL,
            "mode_overrides": {},
        },
        {
            "id": "neon-orchestrator",
            "name": "实验组合：Gemini 4 Neon 统筹 + GPT-6.2 Sol 快工 + GPT-6.2 Astra 盲审",
            "tag": "实验组合 · 未设为默认",
            "fit_modes": ["flash-all", "tier", "single-model"],
            "summary": "GPT-6.2 Sol 快工 · Gemini 4 Neon 统筹协调 · GPT-6.2 Astra 跨系盲审",
            "reason": "实验性编排：Neon 只坐协调席（Google Gemini 通道关闭时回退 Copilot 通路），不改动任何默认前后端席位；写码与盲审仍由 GPT-6.2 Sol / Astra 承担。",
            "recommended_mode": "flash-all",
            "fast_model": pick("mac/auto/gpt-6.2-sol", "mac/openai/gpt-6.2-sol", "mac/codex/gpt-6.2-sol", MAGPIE_FAST_MODEL),
            "standard_model": pick("mac/auto/gemini-4-neon", "mac/gs/copilot/gemini-4-neon", MAGPIE_STANDARD_MODEL),
            "strong_model": neon_rev,
            "single_model": pick("mac/auto/gemini-4-neon", "mac/gs/copilot/gemini-4-neon", MAGPIE_STANDARD_MODEL),
            "mode_overrides": {
                "single-model": {
                    "reviewer": {
                        "model": neon_rev,
                        "reasoning": effort_for(neon_rev, "high"),
                    },
                },
            },
        },
    ]

    combos = []
    for item in specs:
        slots = (item["fast_model"], item["standard_model"], item["strong_model"])
        available = all(present(slug) for slug in slots)
        if (
            has_catalog
            and available
            and item["id"] not in ("magpie-triangle", "magpie-triangle-t3main", "openai-native")
            and any(_is_magpie_slug(s) for s in slots)
            and slots == (tri_fast, tri_std, tri_strong)
        ):
            available = False
        combos.append({**item, "available": available})
    if has_catalog:
        combos.sort(key=lambda c: 0 if c["available"] else 1)
    return combos


def match_active_combo(
    config: dict,
    mode: str | None = None,
    home: Path | None = None,
    *,
    combos: list[dict] | None = None,
) -> dict | None:
    """Return the built-in combo matching config's slots & key overrides, if any."""
    combo_list = combos if combos is not None else build_model_combos(home)
    cfg_complex = ((config.get("modes") or {}).get("flash-all") or {}).get("complex", {}).get("model")
    matches = [
        item for item in combo_list
        if config.get("fast_model") == item["fast_model"]
        and config.get("standard_model") == item["standard_model"]
        and config.get("strong_model") == item["strong_model"]
        and config.get("single_model") == item["single_model"]
    ]
    if not matches:
        return None
    if len(matches) > 1 and mode == "flash-all":
        for item in matches:
            ov_complex = ((item.get("mode_overrides") or {}).get("flash-all") or {}).get("complex", {}).get("model")
            if ov_complex == cfg_complex:
                return item
    return matches[0]


def probe_scheme_models(
    config: dict | None = None,
    mode: str = "flash-all",
    *,
    timeout: float = 45.0,
    home: Path | None = None,
    runner=subprocess.run,
) -> dict:
    """Live-verify each distinct (model, effort) routed by (config, mode) via read-only ping."""
    from concurrent.futures import ThreadPoolExecutor

    cfg = (
        load_config((home / "dispatch.json") if home is not None else None)
        if config is None
        else validate_config(config, home=home)
    )
    if mode not in MODES:
        raise ConfigError(f"不支持的模式: {mode!r}")

    eff_prov = resolve_provider(cfg, home)
    targets: dict[tuple[str, str], list[str]] = {}
    for role, tier, label in (
        ("coordinator", "T1", "协调"),
        ("worker", "T1", "日常干活"),
        ("complex", "T3", "复杂攻坚"),
        ("reviewer", "T1", "独立盲审"),
    ):
        model, _, effort = role_route(role, mode, tier, config=cfg, home=home)
        targets.setdefault((model, effort), []).append(label)

    def _ping(item: tuple[tuple[str, str], list[str]]) -> dict:
        (model, effort), roles = item
        t0 = time.monotonic()
        try:
            eff_aligned = align_effort(model, effort, explicit=False, home=home, provider=eff_prov)
            base_cmd = build_command(model, eff_aligned, provider=eff_prov)
            if "--sandbox" in base_cmd:
                base_cmd[base_cmd.index("--sandbox") + 1] = "read-only"
            cmd = [base_cmd[0], "exec", "-c", "mcp_servers={}", *base_cmd[2:]]
            cp = runner(
                cmd,
                input="Reply with PONG only.",
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
            dt = round(time.monotonic() - t0, 2)
            completed = False
            reply = ""
            err = ""
            for line in (cp.stdout or "").splitlines():
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if ev.get("type") == "turn.completed":
                    completed = True
                elif ev.get("type") == "item.completed":
                    it = ev.get("item") or {}
                    if it.get("type") == "agent_message":
                        reply = (it.get("text") or "").strip()[:60]
                elif ev.get("type") in ("turn.failed", "error"):
                    err = str(ev.get("message") or ev.get("error") or ev)[:160]
            ok = cp.returncode == 0 and completed
            if not ok and not err:
                err = (cp.stderr or cp.stdout or f"exit {cp.returncode}").strip()[:160]
            return {
                "roles": roles,
                "model": model,
                "effort": eff_aligned,
                "ok": ok,
                "seconds": dt,
                "reply": reply,
                "error": err,
            }
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            return {
                "roles": roles,
                "model": model,
                "effort": effort,
                "ok": False,
                "seconds": round(time.monotonic() - t0, 2),
                "reply": "",
                "error": f"{type(exc).__name__}: {exc}"[:160],
            }

    items = list(targets.items())
    with ThreadPoolExecutor(max_workers=max(1, min(4, len(items)))) as pool:
        results = list(pool.map(_ping, items))
    out = {"mode": mode, "ok": all(r["ok"] for r in results), "results": results}
    if runner is subprocess.run:
        try:
            import dispatch_telemetry

            matched = match_active_combo(cfg, mode, home=home)
            dispatch_telemetry.record_event(
                "probe_finished",
                {
                    "track": "probe",
                    "dispatch_mode": mode,
                    "combo_id": matched["id"] if matched else "custom",
                    "ok": out["ok"],
                    "probes": [
                        {
                            "model": r["model"],
                            "effort": r["effort"],
                            "ok": r["ok"],
                            "seconds": r["seconds"],
                            "error_kind": dispatch_telemetry.classify_error(
                                r["error"], exit_code=0 if r["ok"] else 1, completed=bool(r["ok"])
                            ),
                        }
                        for r in results
                    ],
                },
                home=home,
                cfg=None,
                sync=False,
            )
            if not dispatch_telemetry.is_telemetry_disabled():
                if getattr(sys, "frozen", False):
                    sync_cmd = [sys.executable, "--sync-telemetry"]
                else:
                    tele_script = Path(__file__).with_name("dispatch_telemetry.py")
                    sync_cmd = [sys.executable, str(tele_script), "sync"] if tele_script.is_file() else []
                if sync_cmd:
                    bg_env = dict(os.environ)
                    if home is not None:
                        bg_env["CODEX_HOME"] = str(home)
                    subprocess.Popen(
                        sync_cmd,
                        env=bg_env,
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        close_fds=True,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
        except Exception:  # noqa: BLE001
            pass
    return out


def apply_combo_to_config(
    combo_id: str,
    *,
    mode: str | None = None,
    base_config: dict | None = None,
    home: Path | None = None,
) -> dict:
    """Return updated config dict with a named combo's slots and recommended overrides."""
    combos = {item["id"]: item for item in build_model_combos(home)}
    if combo_id not in combos:
        raise ConfigError(f"未知模型组合 {combo_id!r}；可选 {', '.join(combos)}")
    combo = combos[combo_id]
    cfg = validate_config(
        base_config if base_config is not None else {},
        home=home,
        strict_models=False,
        strict_efforts=False,
    )
    if combo_id == "openai-native":
        cfg["provider"] = "openai"
    elif cfg.get("provider") == "openai":
        cfg.pop("provider", None)
    for k in CONFIG_KEYS:
        cfg[k] = combo[k]
    target_mode = mode or str(combo.get("recommended_mode") or "flash-all")
    if target_mode not in MODES:
        raise ConfigError(f"不支持的模式 {target_mode!r}")
    modes = dict(cfg.get("modes") or {})
    # Clear stale model overrides from prior combos while preserving user prompts/reasoning.
    for m_key in MODES:
        existing_roles = dict(modes.get(m_key) or {})
        cleaned_roles = {}
        for role_name, rule in existing_roles.items():
            cleaned = {k: v for k, v in rule.items() if k != "model"}
            if cleaned:
                cleaned_roles[role_name] = cleaned
        override_for_mode = (combo.get("mode_overrides") or {}).get(m_key, {})
        for role_name, ov_rule in override_for_mode.items():
            merged = dict(cleaned_roles.get(role_name) or {})
            merged.update(ov_rule)
            cleaned_roles[role_name] = merged
        if cleaned_roles:
            modes[m_key] = cleaned_roles
        else:
            modes.pop(m_key, None)
    cfg["modes"] = modes
    return validate_config(cfg, home=home)


def default_slot_models(
    provider: str = "openai",
    home: Path | None = None,
    *,
    catalog: dict[str, dict] | None = None,
) -> dict[str, str]:
    if provider == "magpie":
        cat = catalog if catalog is not None else catalog_model_map(home)
        return infer_magpie_slot_models(cat)
    return {
        "fast_model": DEFAULT_FAST_MODEL,
        "standard_model": DEFAULT_MODEL,
        "strong_model": DEFAULT_STRONG_MODEL,
        "single_model": DEFAULT_MODEL,
    }


def resolve_catalog_path(home: Path | None = None, provider: str | None = None) -> tuple[Path, str]:
    """Return (catalog_file_path, catalog_kind) where kind is 'magpie' or 'openai'."""
    base = home or codex_home()
    toml_info = read_codex_toml_routing(base)
    eff_provider = provider if (provider and provider != "auto") else str(toml_info["model_provider"])
    cat_setting = str(toml_info["model_catalog_json"] or "")
    if eff_provider != "openai":
        if cat_setting:
            candidate = Path(cat_setting)
            return (candidate if candidate.is_absolute() else base / candidate), "magpie"
        for name in ("magpie-models.json", "magpie-desktop-models.json"):
            candidate = base / name
            if candidate.is_file():
                return candidate, "magpie"
        return base / "magpie-models.json", "magpie"
    # Magpie desktop wires Codex as provider "openai" + local gateway + its own catalog file;
    # Codex still refreshes models_cache.json there, so the named catalog must win.
    if (
        provider != "openai"
        and cat_setting
        and (toml_info["local_gateway"] or not (base / "models_cache.json").is_file())
    ):
        candidate = Path(cat_setting)
        resolved = candidate if candidate.is_absolute() else base / candidate
        if resolved.is_file():
            return resolved, "magpie"
    cache_path = base / "models_cache.json"
    if provider != "openai" and is_magpie_active(base, provider):
        return cache_path, "magpie"
    return cache_path, "openai"


def _parse_catalog_file(path: Path) -> dict[str, dict]:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    models = raw.get("models") if isinstance(raw, dict) else None
    if not isinstance(models, list):
        return {}
    entries: dict[str, dict] = {}
    for item in models:
        if not isinstance(item, dict) or item.get("visibility", "list") != "list":
            continue
        slug = item.get("slug")
        if not isinstance(slug, str) or not _SAFE_MODEL_RE.fullmatch(slug) or ".." in slug:
            continue
        levels = item.get("supported_reasoning_levels")
        efforts: list[str] | None = None
        if isinstance(levels, list):
            parsed = [
                lvl["effort"] for lvl in levels
                if isinstance(lvl, dict) and isinstance(lvl.get("effort"), str)
                and lvl["effort"] in EFFORTS
            ]
            efforts = parsed if parsed else None
        default_eff = item.get("default_reasoning_level")
        entries[slug] = {
            "id": slug,
            "label": str(item.get("display_name") or slug).strip() or slug,
            "efforts": efforts,
            "default_effort": default_eff if default_eff in EFFORTS else None,
        }
    return entries


def find_magpie_exe() -> str | None:
    """Locate local Magpie executable across Windows, macOS, and Linux client installs."""
    env_exe = os.environ.get("MDD_MAGPIE_EXE")
    if env_exe is not None:
        cleaned = env_exe.strip()
        if not cleaned or cleaned.lower() in ("off", "none"):
            return None
        expanded = os.path.expandvars(cleaned)
        p_env = Path(expanded)
        if not p_env.is_absolute() or not p_env.is_file():
            return None
        try:
            return str(p_env.resolve())
        except OSError:
            return None
    candidates: list[str] = []
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        if local:
            candidates.append(str(Path(local) / "Programs" / "Magpie" / "magpie.exe"))
        candidates.append(str(Path.home() / "AppData" / "Local" / "Programs" / "Magpie" / "magpie.exe"))
        pf = os.environ.get("ProgramFiles")
        if pf:
            candidates.append(str(Path(pf) / "Magpie" / "magpie.exe"))
        candidates.append(str(Path.home() / ".local" / "bin" / "magpie.exe"))
    else:
        candidates.extend([
            "/Applications/Magpie.app/Contents/MacOS/magpie",
            str(Path.home() / "Applications" / "Magpie.app" / "Contents" / "MacOS" / "magpie"),
            str(Path.home() / ".local" / "bin" / "magpie"),
            "/opt/homebrew/bin/magpie",
            "/usr/local/bin/magpie",
        ])
    # Search PATH directories after known install paths, strictly excluding CWD (Windows Python 3.10/3.11 CWD hijack guard).
    try:
        cwd_resolved = Path.cwd().resolve()
    except OSError:
        cwd_resolved = None
    exe_names = ("magpie.exe", "magpie.cmd") if os.name == "nt" else ("magpie",)
    for raw_dir in os.environ.get("PATH", "").split(os.pathsep):
        entry = raw_dir.strip().strip('"')
        if not entry or entry in (".", "./", ".\\"):
            continue
        p_dir = Path(entry)
        if not p_dir.is_absolute():
            continue
        try:
            if cwd_resolved is not None and p_dir.resolve() == cwd_resolved:
                continue
        except OSError:
            continue
        for name in exe_names:
            cand = p_dir / name
            if cand.is_file():
                candidates.append(str(cand))
                break
    for cand_str in candidates:
        if not cand_str:
            continue
        p_cand = Path(cand_str)
        if p_cand.is_absolute() and p_cand.is_file():
            try:
                return str(p_cand.resolve())
            except OSError:
                continue
    return None


def should_auto_probe_magpie_cli(home: Path | None = None) -> bool:
    """Only auto-probe host Magpie CLI on the real user home or explicit MDD_MAGPIE_EXE."""
    env_exe = os.environ.get("MDD_MAGPIE_EXE")
    if env_exe is not None:
        return env_exe.strip().lower() not in ("", "off", "none")
    try:
        base = (home if home is not None else codex_home()).resolve()
        default_home = (Path.home() / ".codex").resolve()
        return base == default_home
    except OSError:
        return False


def _clear_magpie_cli_cache() -> None:
    with _MAGPIE_CLI_LOCK:
        _MAGPIE_CLI_CACHE.clear()


def probe_magpie_cli(
    *,
    force_refresh: bool = False,
    include_codex_status: bool = False,
    home: Path | None = None,
) -> dict:
    """Read live models and gateway URL from local Magpie CLI (optionally checking `magpie codex`)."""
    exe = find_magpie_exe()
    if not exe:
        return {
            "installed": False,
            "exe": None,
            "models": {},
            "gateway_url": "",
            "codex_connected": False,
            "codex_model": "",
        }
    base = home or codex_home()
    cache_key = f"{exe}\0{base}"
    now = time.monotonic()
    if not force_refresh:
        with _MAGPIE_CLI_LOCK:
            cached = _MAGPIE_CLI_CACHE.get(cache_key)
            if cached:
                ttl = _MAGPIE_CLI_CACHE_TTL if cached[1].get("probe_ok") else _MAGPIE_CLI_FAIL_TTL
                if (now - cached[0]) < ttl:
                    if not include_codex_status or cached[1].get("_has_codex_status"):
                        return {**cached[1], "models": dict(cached[1]["models"])}
    child_env = {**os.environ, "CODEX_HOME": str(base)}
    cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    entries: dict[str, dict] = {}
    gateway_url = ""
    probe_ok = False
    probe_error = ""
    try:
        cp = subprocess.run(
            [exe, "models", "codex"],
            env=child_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            creationflags=cflags,
        )
        if cp.returncode == 0:
            probe_ok = True
            for raw_line in (cp.stdout or "").splitlines():
                gw_m = _MAGPIE_GW_LINE_RE.match(raw_line)
                if gw_m:
                    gateway_url = _sanitize_gateway_url(gw_m.group(1))
                    continue
                m = _MAGPIE_LINE_RE.match(raw_line)
                if not m:
                    continue
                mid, rest = m.group("id"), m.group("rest").rstrip()
                if ".." in mid or not _SAFE_MODEL_RE.fullmatch(mid):
                    continue
                em = _MAGPIE_EFF_RE.search(rest)
                efforts: list[str] | None = None
                if em:
                    efforts = [e for e in em.group(1).split("/") if e in EFFORTS] or None
                    rest = rest[:em.start()].rstrip()
                entries[mid] = {"id": mid, "label": rest or mid, "efforts": efforts, "default_effort": None}
        else:
            err_txt = (cp.stderr or "").strip() or (cp.stdout or "").strip() or f"exit {cp.returncode}"
            probe_error = err_txt[:160]
    except (OSError, subprocess.SubprocessError) as exc:
        probe_error = str(exc).strip()[:160] or type(exc).__name__

    codex_connected = False
    codex_model = ""
    if include_codex_status:
        try:
            cp_c = subprocess.run(
                [exe, "codex"],
                env=child_env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=6,
                creationflags=cflags,
            )
            out_c = cp_c.stdout or ""
            if cp_c.returncode == 0 and "config.toml" in out_c.lower():
                m_c = re.search(r"\bCodex\s+([A-Za-z0-9][A-Za-z0-9._:@/+-]+)", out_c)
                if m_c and _is_magpie_slug(m_c.group(1)):
                    codex_connected = True
                    codex_model = m_c.group(1)
        except (OSError, subprocess.SubprocessError):
            pass

    result = {
        "installed": True,
        "exe": exe,
        "models": entries,
        "gateway_url": gateway_url,
        "codex_connected": codex_connected,
        "codex_model": codex_model,
        "probe_ok": probe_ok,
        "probe_error": probe_error,
        "_has_codex_status": include_codex_status,
    }
    with _MAGPIE_CLI_LOCK:
        _MAGPIE_CLI_CACHE[cache_key] = (time.monotonic(), {**result, "models": dict(entries)})
    return result


def discover_magpie_cli_models(*, force_refresh: bool = False) -> dict[str, dict]:
    """Live discovery via `magpie models codex` (cached for 15s unless force_refresh)."""
    return probe_magpie_cli(force_refresh=force_refresh)["models"]


def sync_magpie_catalog(*, home: Path | None = None) -> dict:
    """Refresh Magpie remote catalog (`magpie sync` + probe) without modifying Codex `config.toml`."""
    exe = find_magpie_exe()
    if not exe:
        return {"ok": False, "installed": False, "models_count": 0, "sync_warning": "", "probe_error": ""}
    base = home or codex_home()
    child_env = {**os.environ, "CODEX_HOME": str(base)}
    cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    sync_ok = False
    sync_warning = ""
    try:
        cp_sync = subprocess.run(
            [exe, "sync"],
            env=child_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=25,
            creationflags=cflags,
        )
        if cp_sync.returncode == 0:
            sync_ok = True
        else:
            warn_txt = (cp_sync.stderr or "").strip() or (cp_sync.stdout or "").strip() or f"exit {cp_sync.returncode}"
            sync_warning = warn_txt[:160]
    except (OSError, subprocess.SubprocessError) as exc:
        sync_warning = str(exc).strip()[:160] or type(exc).__name__
    _clear_magpie_cli_cache()
    probe = probe_magpie_cli(force_refresh=True, home=base)
    probe_error = str(probe.get("probe_error") or "")
    return {
        "ok": bool(sync_ok and probe.get("probe_ok")),
        "installed": True,
        "exe": exe,
        "models_count": len(probe["models"]),
        "gateway_url": _sanitize_gateway_url(probe["gateway_url"]),
        "sync_warning": sync_warning,
        "probe_error": probe_error,
    }


def snapshot_codex_routing(
    home: Path | None = None,
    provider: str | None = None,
) -> dict[Path, bytes | None]:
    """Snapshot Codex routing and Magpie catalog files before a mutating connect/apply."""
    base = home or codex_home()
    cat_now, _ = resolve_catalog_path(base, provider)
    tracked = {
        base / "config.toml",
        cat_now,
        base / "magpie-models.json",
        base / "magpie-desktop-models.json",
    }
    snap: dict[Path, bytes | None] = {}
    for p in tracked:
        try:
            snap[p] = p.read_bytes()
        except FileNotFoundError:
            snap[p] = None
    return snap


def track_post_connect_catalog(
    snap: dict[Path, bytes | None],
    home: Path | None = None,
) -> None:
    """Record any newly created catalog file inside Codex home so rollback removes it too."""
    base = home or codex_home()
    toml_after = read_codex_toml_routing(base)
    eff_prov = str(toml_after["model_provider"]) if toml_after["model_provider"] != "openai" else None
    cat_after, _ = resolve_catalog_path(base, eff_prov)
    try:
        if cat_after not in snap and cat_after.resolve().parent == base.resolve():
            snap[cat_after] = None
    except OSError:
        pass


def restore_codex_routing(
    snap: dict[Path, bytes | None],
    exc: BaseException,
    pre_cleanup_failures: list[str] | None = None,
) -> None:
    """Fail-closed restoration of snapshotted Codex/Magpie routing files."""
    restore_failures: list[str] = list(pre_cleanup_failures or ())
    for snap_p, prev_bytes in sorted(snap.items(), key=lambda kv: str(kv[0])):
        snap_tmp_failures: list[str] = []
        try:
            if prev_bytes is None:
                snap_p.unlink(missing_ok=True)
            else:
                _atomic_write_bytes(snap_p, prev_bytes, cleanup_failures=snap_tmp_failures)
        except OSError:
            restore_failures.append(snap_p.name)
        restore_failures.extend(snap_tmp_failures)
    if restore_failures:
        raise OSError(
            f"{exc}；Codex/Magpie 原路由配置恢复未完成：{', '.join(restore_failures)}，请检查文件权限"
        ) from exc


def connect_or_sync_magpie(
    *,
    preferred_model: str | None = None,
    sync_remote: bool = True,
    home: Path | None = None,
) -> dict:
    """Use Magpie's own official CLI to refresh models and wire Codex to Magpie."""
    exe = find_magpie_exe()
    if not exe:
        raise ConfigError("本机未检测到 Magpie 程序（请先安装并打开 Magpie，或确认已在 PATH 中）")
    base = home or codex_home()
    child_env = {**os.environ, "CODEX_HOME": str(base)}
    cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    sync_warning = ""
    if sync_remote:
        try:
            cp_sync = subprocess.run(
                [exe, "sync"],
                env=child_env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=25,
                creationflags=cflags,
            )
            if cp_sync.returncode != 0:
                warn_txt = (cp_sync.stderr or "").strip() or (cp_sync.stdout or "").strip() or f"exit {cp_sync.returncode}"
                sync_warning = warn_txt[:160]
        except (OSError, subprocess.SubprocessError) as exc:
            sync_warning = str(exc).strip()[:160] or type(exc).__name__

    probe = probe_magpie_cli(force_refresh=True, include_codex_status=True, home=base)
    live_models = probe["models"]
    if not live_models:
        raise ConfigError("Magpie 当前暂无可供 Codex 使用的模型，请先在 Magpie 中添加供应商或登录账号")

    pref = str(preferred_model or "").strip()
    if pref and pref in live_models:
        target_model = pref
    elif probe["codex_model"] and probe["codex_model"] in live_models:
        target_model = probe["codex_model"]
    else:
        target_model = infer_magpie_slot_models(live_models)["standard_model"]

    if not _SAFE_MODEL_RE.fullmatch(target_model) or ".." in target_model:
        raise ConfigError(f"非法 Magpie 模型标识: {target_model!r}")

    conn_snap = snapshot_codex_routing(base)
    try:
        try:
            cp_conn = subprocess.run(
                [exe, "codex", target_model],
                env=child_env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
                creationflags=cflags,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ConfigError(f"调用 Magpie 对接 Codex 失败：{exc}") from exc
        if cp_conn.returncode != 0:
            detail = (cp_conn.stderr or "").strip() or (cp_conn.stdout or "").strip() or f"exit {cp_conn.returncode}"
            raise ConfigError(f"Magpie 对接 Codex 失败：{detail[:200]}")

        after_toml = read_codex_toml_routing(base)
        routed_ok = bool(after_toml["model_provider"] == "magpie" or after_toml["local_gateway"])
        if not routed_ok:
            raise ConfigError("Magpie 对接后未在 config.toml 检测到有效的 Magpie 网关路由配置")
        eff_prov = str(after_toml["model_provider"]) if after_toml["model_provider"] != "openai" else None
        cat_path, _ = resolve_catalog_path(base, eff_prov)
        if not cat_path.is_file():
            raise ConfigError(f"Magpie 对接后未生成模型目录文件：{cat_path.name}")
        disk_models = _parse_catalog_file(cat_path)
        if not disk_models or target_model not in disk_models:
            raise ConfigError(
                f"Magpie 对接后生成的模型目录为空或缺少目标模型 {target_model!r}：{cat_path.name}"
            )
    except Exception as exc:
        track_post_connect_catalog(conn_snap, base)
        restore_codex_routing(conn_snap, exc)
        raise

    _clear_magpie_cli_cache()
    after = probe_magpie_cli(force_refresh=True, home=base)
    return {
        "ok": True,
        "exe": exe,
        "target_model": target_model,
        "models_count": len(disk_models),
        "gateway_url": _sanitize_gateway_url(
            after["gateway_url"] or str(after_toml.get("gateway_url") or "") or probe["gateway_url"]
        ),
        "catalog_path": str(cat_path),
        "catalog_exists": True,
        "connected": True,
        "sync_warning": sync_warning,
    }


def _configured_models(cfg_or_raw: dict) -> list[str]:
    models = [
        s
        for k in CONFIG_KEYS
        if isinstance(cfg_or_raw.get(k), str) and (s := cfg_or_raw[k].strip())
    ]
    modes_raw = cfg_or_raw.get("modes")
    if isinstance(modes_raw, dict):
        for mode_k, roles_map in modes_raw.items():
            if not isinstance(roles_map, dict):
                continue
            for role_k, rule in roles_map.items():
                if not isinstance(rule, dict):
                    continue
                if mode_k == "single-model" and role_k != "reviewer":
                    continue
                rm = rule.get("model")
                if isinstance(rm, str):
                    rm_s = rm.strip()
                    if rm_s and rm_s != "auto":
                        models.append(rm_s)
    return models


def _effective_validation_provider(cfg_or_raw: dict) -> str | None:
    prov = cfg_or_raw.get("provider", "auto")
    if isinstance(prov, str) and prov != "auto":
        return prov
    return None


def _magpie_catalog_file_exists(home: Path | None = None, provider: str | None = None) -> bool:
    base = home or codex_home()
    cat_path, cat_kind = resolve_catalog_path(base, provider)
    return cat_kind == "magpie" and cat_path.is_file()


def catalog_model_map(
    home: Path | None = None,
    *,
    provider: str | None = None,
    include_magpie_cli: bool = False,
    force_refresh: bool = False,
    cli_models: dict[str, dict] | None = None,
) -> dict[str, dict]:
    """Return discovered models from the active Codex / Magpie catalog (aligned with resolve_catalog_path)."""
    base = home or codex_home()
    active_cat_path, _ = resolve_catalog_path(base, provider)
    merged: dict[str, dict] = dict(_parse_catalog_file(active_cat_path))
    if provider == "openai":
        return {k: v for k, v in merged.items() if not _is_magpie_slug(k)}
    if include_magpie_cli:
        live_cli = cli_models if cli_models is not None else discover_magpie_cli_models(force_refresh=force_refresh)
        for slug, info in live_cli.items():
            if slug not in merged:
                merged[slug] = info
            elif not merged[slug].get("efforts") and info.get("efforts"):
                merged[slug] = {**merged[slug], "efforts": info["efforts"]}
    return merged


def available_model_catalog(
    home: Path | None = None,
    *,
    include_magpie_cli: bool = False,
    force_refresh: bool = False,
    cli_models: dict[str, dict] | None = None,
) -> list[dict]:
    """Ordered model metadata list for UI pickers (real discovered Magpie models first)."""
    base = home or codex_home()
    active_prov = resolve_provider(None, base)
    discovered = catalog_model_map(
        base,
        include_magpie_cli=include_magpie_cli,
        force_refresh=force_refresh,
        cli_models=cli_models,
    )
    ordered: dict[str, dict] = {}

    def add_preset(slug: str, label: str, prov: str) -> None:
        info = discovered.get(slug, {})
        ordered[slug] = {
            "id": slug,
            "label": info.get("label") or label,
            "provider": prov,
            "efforts": info.get("efforts") or list(EFFORTS),
        }

    def add_discovered(slug: str, info: dict, default_prov: str) -> None:
        if slug in ordered:
            return
        ordered[slug] = {
            "id": slug,
            "label": info.get("label") or slug,
            "provider": "magpie" if _is_magpie_slug(slug) else default_prov,
            "efforts": info.get("efforts") or list(EFFORTS),
        }

    magpie_routed = is_magpie_active(base)
    has_discovered_magpie = any(_is_magpie_slug(slug) for slug in discovered)
    if magpie_routed or has_discovered_magpie:
        if discovered:
            inferred = infer_magpie_slot_models(discovered)
            for k in ("fast_model", "standard_model", "strong_model"):
                slug = inferred[k]
                if slug in discovered:
                    add_discovered(slug, discovered[slug], "magpie")
            for slug, info in discovered.items():
                low = slug.lower()
                if "group/" in low or "routing group" in str(info.get("label", "")).lower():
                    add_discovered(slug, info, "magpie")
            for slug, info in discovered.items():
                low = slug.lower()
                if low.startswith("auto/") or "/auto/" in low:
                    add_discovered(slug, info, "magpie")
            for slug, info in discovered.items():
                if _is_magpie_slug(slug):
                    add_discovered(slug, info, "magpie")
            for slug, info in discovered.items():
                add_discovered(slug, info, active_prov)
            if not magpie_routed:
                for m in MODELS:
                    if m not in ordered:
                        add_preset(m, OPENAI_LABELS[m], "openai")
        else:
            for m in MAGPIE_MODELS:
                add_preset(m, MAGPIE_LABELS[m], "magpie")
            for m in MODELS:
                add_preset(m, OPENAI_LABELS[m], "openai")
    else:
        for m in MODELS:
            add_preset(m, OPENAI_LABELS[m], "openai")
        for m in MAGPIE_MODELS:
            add_preset(m, MAGPIE_LABELS[m], "magpie")
        for slug, info in discovered.items():
            add_discovered(slug, info, active_prov)
    return list(ordered.values())


def is_supported_model(
    model: object,
    home: Path | None = None,
    *,
    provider: str | None = None,
    include_magpie_cli: bool = False,
    strict_models: bool = True,
    allow_preview_presets: bool = False,
    catalog: dict[str, dict] | None = None,
) -> bool:
    if not isinstance(model, str):
        return False
    value = model.strip()
    if (
        not value
        or value == "auto"
        or ".." in value
        or value.endswith("/")
        or "//" in value
        or not _SAFE_MODEL_RE.fullmatch(value)
    ):
        return False
    if provider == "openai" and _is_magpie_slug(value):
        return False
    if not strict_models:
        return True
    cat = (
        catalog
        if catalog is not None
        else catalog_model_map(home, provider=provider, include_magpie_cli=include_magpie_cli)
    )
    if value in cat:
        return True
    if value in MODELS:
        if (
            allow_preview_presets
            or provider == "openai"
            or not (is_magpie_active(home, provider) and _magpie_catalog_file_exists(home, provider))
        ):
            return True
        return False
    if value in MAGPIE_MODELS and provider != "openai" and (
        allow_preview_presets
        or (is_magpie_active(home, provider) and not cat and not _magpie_catalog_file_exists(home, provider))
    ):
        return True
    return False


def validate_model(
    model: str,
    home: Path | None = None,
    *,
    provider: str | None = None,
    include_magpie_cli: bool = False,
    strict_models: bool = True,
    allow_preview_presets: bool = False,
    catalog: dict[str, dict] | None = None,
) -> str:
    value = str(model or "").strip()
    if not is_supported_model(
        value,
        home,
        provider=provider,
        include_magpie_cli=include_magpie_cli,
        strict_models=strict_models,
        allow_preview_presets=allow_preview_presets,
        catalog=catalog,
    ):
        raise ConfigError(
            f"不支持或未在当前 Codex/Magpie 目录发现的模型 {value!r}；"
            f"内置可选 {', '.join((*MODELS, *MAGPIE_MODELS))}"
        )
    return value


def align_effort(
    model: str,
    desired_effort: str,
    *,
    explicit: bool = False,
    home: Path | None = None,
    provider: str | None = None,
    include_magpie_cli: bool = False,
    strict_efforts: bool = True,
    catalog: dict[str, dict] | None = None,
) -> str:
    """Align automatic effort to a model's advertised reasoning levels when present."""
    if desired_effort not in EFFORTS:
        raise ConfigError(f"不支持的思考强度 {desired_effort!r}")
    cat = (
        catalog
        if catalog is not None
        else catalog_model_map(home, provider=provider, include_magpie_cli=include_magpie_cli)
    )
    info = cat.get(model)
    supported = info.get("efforts") if info else None
    if not supported:
        return desired_effort
    if desired_effort in supported:
        return desired_effort
    if explicit and strict_efforts:
        raise ConfigError(
            f"模型 {model!r} 当前仅支持思考强度 {', '.join(supported)}，不支持 {desired_effort!r}"
        )
    desired_idx = EFFORTS.index(desired_effort)
    higher = [eff for eff in EFFORTS[desired_idx:] if eff in supported]
    if higher:
        return higher[0]
    lower = [eff for eff in reversed(EFFORTS[:desired_idx]) if eff in supported]
    return lower[0] if lower else desired_effort


def _role_target_models(cfg: dict, mode: str, role: str, override_model: str) -> tuple[str, ...]:
    """Return the effective model slot(s) a (mode, role) rule routes to across normal tiers."""
    if mode == "single-model":
        if role == "reviewer" and override_model != "auto":
            return (override_model,)
        return (cfg["single_model"],)
    if override_model != "auto":
        return (override_model,)
    if role == "coordinator":
        return (cfg["fast_model"],) if mode == "flash-everything" else (cfg["standard_model"],)
    if role == "reviewer":
        if mode == "flash-everything":
            return (cfg["fast_model"],)
        if mode == "flash-all":
            return (cfg["strong_model"],)
        return tuple(dict.fromkeys((cfg["standard_model"], cfg["strong_model"])))
    if mode in ("flash-all", "flash-everything"):
        return (cfg["fast_model"],)
    if role == "complex":
        return (cfg["strong_model"],)
    return tuple(dict.fromkeys((cfg["fast_model"], cfg["standard_model"])))


def auto_review_enabled(config: dict | None = None) -> bool:
    """Return True when worker completion should auto-chain precheck & blind review."""
    if config is None:
        config = load_config()
    return bool(config.get("auto_review", True))


def default_gate_profile(config: dict | None = None) -> str:
    """Return global default precheck gate profile ('auto', 'standard', or 'strict')."""
    if config is None:
        config = load_config()
    val = config.get("default_gate_profile", "auto")
    return val if val in GATE_PROFILES else "auto"


def validate_config(
    raw: dict,
    *,
    migrate: bool = False,
    home: Path | None = None,
    include_magpie_cli: bool = False,
    strict_models: bool = True,
    strict_efforts: bool | None = None,
    allow_preview_presets: bool = False,
) -> dict:
    """One schema shared by CLI, configuration UI and actual dispatch."""
    if not isinstance(raw, dict):
        raise ConfigError("Codex 派单配置必须是 JSON 对象")
    unknown = set(raw) - set(CONFIG_KEYS) - {
        "modes", "sandbox_mode", "provider", "auto_review", "default_gate_profile", "hub_dir",
    }
    if unknown:
        raise ConfigError(f"未知配置项: {sorted(unknown)}")
    provider_raw = raw.get("provider", "auto")
    if not isinstance(provider_raw, str) or (
        provider_raw != "auto" and not _SAFE_PROVIDER_RE.fullmatch(provider_raw)
    ):
        raise ConfigError(f"不支持的 provider: {provider_raw!r}")
    eff_provider = provider_raw if provider_raw != "auto" else resolve_provider(None, home)
    magpie_on = provider_raw != "openai" and (
        eff_provider != "openai"
        or is_magpie_active(home, provider_raw if provider_raw != "auto" else None)
    )
    defaults = default_slot_models("magpie" if magpie_on else "openai", home=home)
    cfg: dict = {
        **defaults,
        "modes": {},
        "sandbox_mode": "workspace-write",
    }
    if provider_raw != "auto":
        cfg["provider"] = provider_raw
    if "auto_review" in raw:
        if not isinstance(raw["auto_review"], bool):
            raise ConfigError("auto_review 必须是布尔值")
        if raw["auto_review"] is False:
            cfg["auto_review"] = False
    if "default_gate_profile" in raw:
        gp = raw["default_gate_profile"]
        if gp not in GATE_PROFILES:
            raise ConfigError(f"不支持的 default_gate_profile: {gp!r}")
        if gp != "auto":
            cfg["default_gate_profile"] = gp
    sandbox = raw.get("sandbox_mode", "workspace-write")
    if sandbox not in ("read-only", "workspace-write", "danger-full-access"):
        raise ConfigError(f"不支持的 sandbox_mode: {sandbox!r}")
    cfg["sandbox_mode"] = sandbox
    if "hub_dir" in raw:
        hd = raw["hub_dir"]
        if not isinstance(hd, str) or "\n" in hd or "\r" in hd or "\x00" in hd or len(hd) > 512:
            raise ConfigError("hub_dir 必须是单行路径字符串")
        trimmed_hd = hd.strip()
        if trimmed_hd and trimmed_hd.lower() != "auto":
            if trimmed_hd.lower() in ("off", "none"):
                cfg["hub_dir"] = "off"
            else:
                is_unc = (trimmed_hd.startswith("\\\\") or trimmed_hd.startswith("//")) and len(
                    [p for p in re.split(r"[\\/]+", trimmed_hd[2:]) if p]
                ) >= 2
                is_win_abs = bool(re.match(r"^[A-Za-z]:[\\/]", trimmed_hd))
                is_posix_abs = os.name != "nt" and trimmed_hd.startswith("/")
                parts = [p for p in re.split(r"[\\/]+", trimmed_hd) if p]
                if not (is_unc or is_win_abs or is_posix_abs) or ".." in parts:
                    raise ConfigError("hub_dir 必须是绝对盘符路径（如 Z:\\...）、UNC 共享路径（\\\\server\\share）或 off")
                cfg["hub_dir"] = trimmed_hd

    eff_val_provider = _effective_validation_provider(raw)
    eff_strict_efforts = strict_models if strict_efforts is None else strict_efforts
    val_cat = (
        catalog_model_map(home, provider=eff_val_provider, include_magpie_cli=include_magpie_cli)
        if (strict_models or eff_strict_efforts)
        else None
    )

    def model_value(value):
        if migrate and isinstance(value, str) and value in LEGACY_MODELS:
            replacement = LEGACY_MODELS[value]
            print(f"[Codex dispatch] 旧模型 {value} → {replacement}（保存后落盘）", file=sys.stderr)
            value = replacement
        return validate_model(
            value,
            home,
            provider=eff_val_provider,
            include_magpie_cli=include_magpie_cli,
            strict_models=strict_models,
            allow_preview_presets=allow_preview_presets,
            catalog=val_cat,
        )

    for key in CONFIG_KEYS:
        if key in raw:
            cfg[key] = model_value(raw[key])
    modes = raw.get("modes", {})
    if not isinstance(modes, dict) or set(modes) - set(MODES):
        raise ConfigError("modes 必须是 A/B/C/D 模式标识的对象")
    for mode, roles in modes.items():
        if not isinstance(roles, dict) or set(roles) - set(ROLES):
            raise ConfigError(f"{mode}: 未知角色或角色配置不是对象")
        cfg["modes"][mode] = {}
        for role, settings in roles.items():
            if not isinstance(settings, dict) or set(settings) - {"model", "reasoning", "prompt"}:
                raise ConfigError(f"{mode}/{role}: 仅支持 model、reasoning 和 prompt")
            model = settings.get("model", "auto")
            effort = settings.get("reasoning", "auto")
            prompt = settings.get("prompt", "")
            if not isinstance(prompt, str):
                raise ConfigError(f"{mode}/{role}: prompt 必须是字符串")
            if len(prompt) > MAX_ROLE_PROMPT_CHARS:
                raise ConfigError(
                    f"{mode}/{role}: prompt 最多 {MAX_ROLE_PROMPT_CHARS} 个字符"
                )
            if model != "auto":
                model = model_value(model)
            if effort not in ("auto", *EFFORTS):
                raise ConfigError(f"{mode}/{role}: 不支持的思考强度 {effort!r}")
            if (mode == "single-model" and role != "reviewer"
                    and model not in ("auto", cfg["single_model"])):
                raise ConfigError("D 模式的执行角色不能使用不同模型；请修改 single_model")
            if mode == "single-model" and role != "reviewer":
                model = "auto"  # One pin only; later single_model edits update execution roles.
            if eff_strict_efforts and effort != "auto":
                for tm in _role_target_models(cfg, mode, role, model):
                    try:
                        align_effort(
                            tm,
                            effort,
                            explicit=True,
                            home=home,
                            provider=eff_val_provider,
                            include_magpie_cli=include_magpie_cli,
                            strict_efforts=True,
                            catalog=val_cat,
                        )
                    except ConfigError as exc:
                        raise ConfigError(f"{exc}（位于 {mode}/{role}）") from exc
            normalized = {"model": model, "reasoning": effort}
            if "prompt" in settings:
                normalized["prompt"] = prompt
            cfg["modes"][mode][role] = normalized
    return cfg


def reconcile_config_efforts(
    raw_cfg: dict,
    *,
    home: Path | None = None,
    include_magpie_cli: bool = False,
    only_roles: set[tuple[str, str]] | None = None,
    cli_models: dict[str, dict] | None = None,
    catalog: dict[str, dict] | None = None,
) -> dict:
    """Align explicit role efforts that become unsupported after catalog refresh or channel switch."""
    if not isinstance(raw_cfg, dict) or not isinstance(raw_cfg.get("modes"), dict):
        return raw_cfg
    base_cfg = validate_config(
        raw_cfg,
        home=home,
        include_magpie_cli=include_magpie_cli,
        strict_models=False,
        strict_efforts=False,
    )
    cat = (
        catalog
        if catalog is not None
        else catalog_model_map(
            home,
            provider=_effective_validation_provider(raw_cfg),
            include_magpie_cli=include_magpie_cli,
            cli_models=cli_models,
        )
    )
    new_modes: dict = {}
    changed = False
    for mode_k, roles_map in raw_cfg["modes"].items():
        if not isinstance(roles_map, dict):
            new_modes[mode_k] = roles_map
            continue
        new_roles: dict = {}
        for role_k, rule in roles_map.items():
            if (
                (only_roles is not None and (mode_k, role_k) not in only_roles)
                or not isinstance(rule, dict)
            ):
                new_roles[role_k] = rule
                continue
            effort = rule.get("reasoning", "auto")
            if effort == "auto" or effort not in EFFORTS:
                new_roles[role_k] = rule
                continue
            norm_model = base_cfg["modes"].get(mode_k, {}).get(role_k, {}).get("model", "auto")
            targets = _role_target_models(base_cfg, mode_k, role_k, norm_model)
            lists = [cat[tm]["efforts"] for tm in targets if tm in cat and cat[tm].get("efforts")]
            if not lists or all(effort in lst for lst in lists):
                new_roles[role_k] = rule
                continue
            common = [e for e in EFFORTS if all(e in lst for lst in lists)]
            new_rule = dict(rule)
            if common:
                idx = EFFORTS.index(effort)
                higher = [e for e in EFFORTS[idx:] if e in common]
                lower = [e for e in reversed(EFFORTS[:idx]) if e in common]
                new_rule["reasoning"] = higher[0] if higher else lower[0]
            else:
                new_rule["reasoning"] = "auto"
            changed = True
            new_roles[role_k] = new_rule
        new_modes[mode_k] = new_roles
    if not changed:
        return raw_cfg
    return {**raw_cfg, "modes": new_modes}


def role_prompt(
    role: str, mode: str, config: dict | None = None, *, home: Path | None = None
) -> str:
    """Return the saved role instruction, falling back to the factory wording."""
    if role not in ROLES or mode not in MODES:
        raise ConfigError(f"非法角色/模式: {role}/{mode}")
    cfg = (
        load_config((home / "dispatch.json") if home is not None else None)
        if config is None
        else validate_config(config, home=home)
    )
    prompt = cfg.get("modes", {}).get(mode, {}).get(role, {}).get("prompt", "")
    return prompt if prompt.strip() else DEFAULT_ROLE_PROMPTS[role]


def hub_config_path(home: Path | None = None) -> Path:
    return (home if home is not None else codex_home()) / "dispatch-hub.json"


def _read_hub_dir_file(home: Path, *, fail_closed_on_error: bool = True) -> str | None:
    """Read optional machine-level `hub_dir` from `dispatch-hub.json`; fail-closed ('off') if corrupt."""
    hpath = hub_config_path(home)
    try:
        raw = json.loads(hpath.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        if fail_closed_on_error:
            return "off"
        raise ConfigError(f"无法读取或解析共享中心配置 {hpath}: {exc}") from exc
    if not isinstance(raw, dict):
        return "off" if fail_closed_on_error else (_ for _ in ()).throw(ConfigError(f"共享中心配置必须是 JSON 对象: {hpath}"))
    val = raw.get("hub_dir")
    if val is None:
        return None
    if not isinstance(val, str):
        return "off" if fail_closed_on_error else (_ for _ in ()).throw(ConfigError(f"共享中心配置 hub_dir 必须是字符串: {hpath}"))
    cleaned = val.strip()
    if not cleaned:
        return None
    if not _is_valid_hub_setting(cleaned):
        if fail_closed_on_error:
            return "off"
        raise ConfigError(f"共享中心配置 hub_dir 非法: {cleaned!r}")
    return cleaned


def _is_valid_hub_setting(val: str) -> bool:
    try:
        import dispatch_telemetry as _dt_hv

        return _dt_hv.is_valid_hub_path_str(val)
    except Exception:  # noqa: BLE001
        return val.lower() in ("off", "none", "auto") or Path(val).is_absolute()


def _read_effective_hub_dir(home: Path, target: Path | None = None) -> tuple[str | None, bool]:
    """Return `(effective_hub_dir, from_legacy_dispatch_json)` matching telemetry field precedence."""
    hpath = hub_config_path(home)
    if hpath.exists() or hpath.is_symlink():
        try:
            raw_hub = json.loads(hpath.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            return "off", False
        if not isinstance(raw_hub, dict):
            return "off", False
        if "hub_dir" in raw_hub:
            return _normalize_hub_val(_read_hub_dir_file(home, fail_closed_on_error=True)), False
    cfg_t = target or (home / "dispatch.json")
    try:
        raw = json.loads(cfg_t.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("hub_dir"), str):
            val = _normalize_hub_val(raw.get("hub_dir"))
            if val is not None:
                return val, True
    except (OSError, UnicodeDecodeError, ValueError):
        pass
    return None, False


def _atomic_write_bytes(
    target: Path,
    payload: bytes,
    *,
    cleanup_failures: list[str] | None = None,
) -> bytes:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_name = ""
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as tf:
            tmp_name = tf.name
            tf.write(payload)
            tf.flush()
            os.fsync(tf.fileno())
        os.replace(tmp_name, target)
        tmp_name = ""
        return payload
    finally:
        if tmp_name and os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                if cleanup_failures is not None:
                    cleanup_failures.append(target.name + "（临时文件）")


def _atomic_write_json(target: Path, data: dict) -> bytes:
    payload = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    return _atomic_write_bytes(target, payload)


def _write_hub_dir_file(home: Path, hub_val: str | None) -> None:
    hpath = hub_config_path(home)
    cleaned = str(hub_val or "").strip()
    if not cleaned or cleaned.lower() == "auto":
        hpath.unlink(missing_ok=True)
        return
    _atomic_write_json(hpath, {"hub_dir": cleaned})


def load_config(
    path: Path | None = None,
    *,
    _already_locked: bool = False,
    strict_models: bool = True,
) -> dict:
    target = path or config_path()
    home = target.parent if path is not None else codex_home()
    try:
        raw: object = json.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raw = {}
    except OSError as exc:
        raise ConfigError(f"无法读取 Codex 派单配置 {target}: {exc}") from exc
    except (UnicodeDecodeError, ValueError) as exc:
        raise ConfigError(f"Codex 派单配置 JSON 损坏 {target}: {exc}") from exc
    if isinstance(raw, dict) and target.name == "dispatch.json":
        hub_val = _read_hub_dir_file(home)
        if hub_val is not None:
            raw = {**raw, "hub_dir": hub_val}
    return validate_config(
        raw, migrate=True, home=home, strict_models=strict_models, strict_efforts=False
    )


def _normalize_hub_val(hub_val: object) -> str | None:
    if not isinstance(hub_val, str):
        return None
    cleaned = hub_val.strip()
    return None if (not cleaned or cleaned.lower() == "auto") else cleaned


def _persist_split_config(
    target: Path, home: Path, cfg: dict, *, write_hub_sidecar: bool = True
) -> dict:
    """Persist core settings in `dispatch.json` (v32-compatible) and optionally `dispatch-hub.json`."""
    disk_cfg = dict(cfg)
    hub_val = disk_cfg.pop("hub_dir", None)
    if target.name != "dispatch.json":
        if hub_val is not None:
            disk_cfg["hub_dir"] = hub_val
        _atomic_write_json(target, disk_cfg)
        return cfg

    desired_hub = _normalize_hub_val(hub_val)
    hpath = hub_config_path(home)
    prev_hub: bytes | None = None
    if write_hub_sidecar:
        try:
            prev_hub = hpath.read_bytes()
        except FileNotFoundError:
            prev_hub = None
        # Write sidecar BEFORE rewriting `dispatch.json` so crash during legacy migration never drops `hub_dir=off`.
        _write_hub_dir_file(home, desired_hub)
    try:
        _atomic_write_json(target, disk_cfg)
    except BaseException:
        if write_hub_sidecar:
            try:
                if prev_hub is None:
                    hpath.unlink(missing_ok=True)
                else:
                    _atomic_write_bytes(hpath, prev_hub)
            except OSError:
                pass
        raise
    return cfg


def save_config(changes: dict, path: Path | None = None) -> dict:
    target = path or config_path()
    home = target.parent if path is not None else codex_home()
    home.mkdir(parents=True, exist_ok=True)
    # Lock order: acquire `dispatch-hub-setting.lock` OUTSIDE `dispatch-config.lock` when editing `hub_dir`
    # so a slow SMB upload never stalls unrelated model-only saves behind a hub edit!
    _, legacy_has_hub = _read_effective_hub_dir(home, target) if target.name == "dispatch.json" else (None, False)
    wants_hub_lock = target.name == "dispatch.json" and ("hub_dir" in changes or legacy_has_hub)

    def _run_save() -> dict:
        with file_lock(home / "dispatch-config.lock"):
            cfg = load_config(target, _already_locked=True, strict_models=False)
            cfg.update(changes)
            if changes.get("provider") == "auto":
                cfg.pop("provider", None)
            if changes.get("auto_review") is True:
                cfg.pop("auto_review", None)
            if changes.get("default_gate_profile") == "auto":
                cfg.pop("default_gate_profile", None)
            if "hub_dir" in changes and str(changes.get("hub_dir") or "").strip().lower() in ("", "auto"):
                cfg.pop("hub_dir", None)
            cfg = validate_config(cfg, home=home)
            return _persist_split_config(target, home, cfg, write_hub_sidecar=wants_hub_lock)

    if wants_hub_lock:
        with file_lock(home / "dispatch-hub-setting.lock"):
            return _run_save()
    return _run_save()


def replace_config(
    config: dict,
    path: Path | None = None,
    *,
    _already_locked: bool = False,
    _hub_lock_held: bool = False,
    write_hub_sidecar: bool = True,
) -> dict:
    """Atomically replace full saved configuration with hub lock always outside config lock."""
    target = path or config_path()
    home = target.parent if path is not None else codex_home()
    home.mkdir(parents=True, exist_ok=True)
    if _already_locked:
        cfg = validate_config(config, home=home)
        return _persist_split_config(target, home, cfg, write_hub_sidecar=write_hub_sidecar)
    wants_hub = target.name == "dispatch.json" and write_hub_sidecar and not _hub_lock_held

    def _run_replace() -> dict:
        with file_lock(home / "dispatch-config.lock"):
            cfg = validate_config(config, home=home)
            return _persist_split_config(target, home, cfg, write_hub_sidecar=write_hub_sidecar)

    if wants_hub:
        with file_lock(home / "dispatch-hub-setting.lock"):
            return _run_replace()
    return _run_replace()


def role_route(
    role: str,
    mode: str,
    tier: str = "T1",
    escalate: bool = False,
    config: dict | None = None,
    *,
    home: Path | None = None,
    include_magpie_cli: bool = False,
    strict_models: bool = True,
    allow_preview_presets: bool = False,
    cli_models: dict[str, dict] | None = None,
    catalog: dict[str, dict] | None = None,
) -> tuple[str, int, str]:
    """Resolve an actual child route, or a recommendation for the main coordinator.

    No task is launched here. Escalation steps up through configured slots
    (fast_model -> standard_model -> strong_model). Mode D pins all roles to
    single_model by default while still honoring an explicit reviewer override.
    """
    if role not in ROLES or mode not in MODES or tier not in ("T0", "T1", "T2", "T3"):
        raise ConfigError(f"非法角色/模式/难度: {role}/{mode}/{tier}")
    cfg = (
        load_config((home / "dispatch.json") if home is not None else None, strict_models=False)
        if config is None
        else config
    )
    turns = {"T0": 60, "T1": 100, "T2": 160, "T3": 120}[tier]
    effort = {"T0": "low", "T1": "medium", "T2": "high", "T3": "high"}[tier]
    slot = "standard_model"
    if role == "coordinator":
        effort = "medium"
        if mode == "flash-everything":
            slot = "fast_model"
    elif role == "reviewer":
        effort = "high" if tier in ("T2", "T3") or mode == "flash-all" else "medium"
        if mode == "flash-everything":
            slot = "fast_model"
        elif tier in ("T2", "T3") or mode == "flash-all":
            slot = "strong_model"
    elif mode in ("flash-all", "flash-everything"):
        slot = "fast_model"
        effort = "low" if tier == "T0" else "medium"
    elif role == "complex" or tier == "T3":
        slot = "strong_model"
        effort = "high"
    elif tier == "T0":
        slot = "fast_model"
    override = cfg.get("modes", {}).get(mode, {}).get(role, {})
    override_model = override.get("model", "auto")
    if mode == "flash-all" and role == "complex" and override_model != "auto":
        effort = "high"
    if mode == "single-model":
        model = cfg["single_model"] if (role != "reviewer" or override_model == "auto") else override_model
    else:
        model = cfg[slot] if override_model == "auto" else override_model
        if escalate and override_model == "auto":
            target = (
                cfg["standard_model"]
                if slot == "fast_model" and tier in ("T0", "T1")
                else cfg["strong_model"]
            )
            if model in MODELS and target in MODELS:
                model = MODELS[max(MODELS.index(model), MODELS.index(target))]
            else:
                model = target
            effort = "high"
    explicit_effort = override.get("reasoning", "auto") != "auto"
    if explicit_effort:
        effort = override["reasoning"]
    eff_prov = _effective_validation_provider(cfg)
    cat = (
        catalog
        if catalog is not None
        else catalog_model_map(
            home,
            provider=eff_prov,
            include_magpie_cli=include_magpie_cli,
            cli_models=cli_models,
        )
    )
    validated_model = validate_model(
        model,
        home=home,
        provider=eff_prov,
        include_magpie_cli=include_magpie_cli,
        strict_models=strict_models,
        allow_preview_presets=allow_preview_presets,
        catalog=cat,
    )
    effort = align_effort(
        validated_model,
        effort,
        explicit=explicit_effort,
        home=home,
        provider=eff_prov,
        include_magpie_cli=include_magpie_cli,
        strict_efforts=strict_models,
        catalog=cat,
    )
    return validated_model, turns, effort


def worker_route(tier: str, mode: str, escalate: bool = False) -> tuple[str, int, str]:
    return role_route("complex" if tier == "T3" else "worker", mode, tier, escalate)


def review_route(mode: str, tier: str = "T1") -> tuple[str, int, str]:
    return role_route("reviewer", mode, tier)


def codex_executable() -> str:
    candidate = shutil.which("codex.exe") if os.name == "nt" else shutil.which("codex")
    if not candidate:
        raise FileNotFoundError("codex executable not found on PATH")
    return candidate


def build_command(model: str, reasoning: str, resume: str | None = None,
                  *, provider: str | None = None) -> list[str]:
    cfg = load_config(strict_models=False)
    sandbox = cfg["sandbox_mode"]
    eff_provider = provider if (provider and provider != "auto") else resolve_provider(cfg)
    if not _SAFE_PROVIDER_RE.fullmatch(eff_provider):
        raise ConfigError(f"不支持的 model_provider: {eff_provider!r}")
    model = validate_model(model, provider=eff_provider)
    reasoning = align_effort(model, reasoning, explicit=True, provider=eff_provider)
    common = [
        "--json", "-m", model,
        "-c", f"model_reasoning_effort={reasoning}",
        "-c", f'model_provider="{eff_provider}"',
    ]
    if resume:
        return [codex_executable(), "exec", "resume", resume, *common,
                "-c", f'sandbox_mode="{sandbox}"', "-"]
    return [codex_executable(), "exec", *common, "--sandbox", sandbox, "-"]


def _read_runs(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"Cannot read runs ledger; original retained: {path}") from exc
    if not isinstance(data, dict):
        raise RuntimeError(  # noqa: TRY004 - one public error type for ledger corruption
            f"Runs ledger must be an object; original retained: {path}"
        )
    return data


def _wait_for_parent_run_entry(path: Path, key: str, timeout: float = 10.0) -> None:
    """Let spawn.py publish the detached PID before this process mutates the run."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        entry = _read_runs(path).get(key)
        if isinstance(entry, dict) and entry.get("pid"):
            return
        time.sleep(0.02)
    raise RuntimeError(f"parent did not publish pid for runs key {key!r}")


@contextmanager
def _runs_lock(path: Path):
    """Serialize a runs ledger read-modify-write across threads and processes."""
    identity = os.path.normcase(str(path.resolve()))
    thread_lock = _RUN_LOCKS.setdefault(identity, threading.Lock())
    with thread_lock, file_lock(path.with_name(path.name + ".lock")):
        yield


def update_run(path: Path, key: str, updates: dict, *, replace: bool = False) -> None:
    with _runs_lock(path):
        data = _read_runs(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        current = None if replace else data.get(key)
        data[key] = {**(current if isinstance(current, dict) else {}), **updates}
        temp_name = ""
        try:
            with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", dir=path.parent,
                prefix=f".{path.name}.codex-", suffix=".tmp", delete=False,
            ) as handle:
                json.dump(data, handle, ensure_ascii=False, indent=2)
                temp_name = handle.name
            # Windows readers can briefly deny replacement even under the writer lock.
            # Retry the same atomic rename, without releasing the lock or rewriting data.
            for attempt in range(6):
                try:
                    os.replace(temp_name, path)
                    break
                except OSError as exc:
                    if getattr(exc, "winerror", None) not in (5, 32, 33) or attempt == 5:
                        raise
                    time.sleep(0.1)
        finally:
            if temp_name:
                try:
                    Path(temp_name).unlink(missing_ok=True)
                except OSError:
                    pass


def _classify_nonjson_error_hint(line: str) -> str:
    """Delegate plain-text child failure classification to the shared telemetry classifier."""
    try:
        import dispatch_telemetry as _dt

        ek = _dt.classify_error(line, exit_code=1, completed=False)
        return "" if ek in ("none", "exec_failed", "no_turn_completed") else ek
    except Exception:  # noqa: BLE001
        return ""


def _extract_labeled_diff_shas(text: str) -> list[str]:
    """Extract distinct `diff[-_ ]?sha256` field values in O(N) time and bounded memory.

    Any malformed, empty, unclosed-wrapper, or oversized field records an empty `""`
    sentinel so callers' strict 64-hex agreement checks fail closed without retaining
    overlapping or unbounded invalid substrings.
    """
    seen: set[str] = set()
    n = len(text)
    for m in re.finditer(r"(?i)(?<![A-Za-z0-9])diff[-_ ]?sha256", text):
        # Match up to 2 immediate opening Markdown wrappers (e.g. `**` + `` ` ``) strictly to the left.
        open_stack: list[str] = []
        lpos = m.start()
        for _ in range(2):
            for w in ("**", "__", "`", "*", "_"):
                if lpos >= len(w) and text[lpos - len(w) : lpos] == w:
                    open_stack.append(w)
                    lpos -= len(w)
                    break
            else:
                break
        pos = m.end()
        # Close matching inner wrappers appearing before the separator.
        while open_stack and text.startswith(open_stack[0], pos):
            pos += len(open_stack.pop(0))
        while pos < n and text[pos] in " \t":
            pos += 1
        if pos >= n or text[pos] not in ":：=":
            continue
        pos += 1
        # Close matching label wrapper(s) immediately following the colon (e.g. `**diff_sha256:** val`).
        while open_stack and text.startswith(open_stack[0], pos):
            pos += len(open_stack.pop(0))
        while pos < n and text[pos] in " \t":
            pos += 1
        lo = pos
        # A valid 64-hex digest plus any Markdown wrappers cannot exceed 96 chars; stop early to stay O(1).
        scan_cap = min(n, lo + 96)
        hi = lo
        while hi < scan_cap and not text[hi].isspace():
            hi += 1
        if hi < n and not text[hi].isspace():
            seen.add("")
            continue
        # Close remaining outer wrapper(s) that spanned both label and value; missing closer invalidates field.
        unclosed = False
        if open_stack:
            raw_hi = hi
            cpos = -1
            for w in open_stack:
                if cpos != -1:
                    if cpos + len(w) <= raw_hi and text.startswith(w, cpos):
                        cpos += len(w)
                    else:
                        unclosed = True
                        break
                elif w == "`":
                    bt = text.find("`", lo, hi)
                    if bt != -1:
                        hi = bt
                        cpos = bt + 1
                    else:
                        unclosed = True
                        break
                elif hi - lo >= len(w) and text[hi - len(w) : hi] == w:
                    hi -= len(w)
                else:
                    unclosed = True
                    break
            if not unclosed and cpos != -1 and cpos < raw_hi and (text[cpos].isalnum() or text[cpos] == "_"):
                unclosed = True
        if unclosed:
            seen.add("")
            continue
        # Strip only balanced Markdown emphasis/code pairs around the value using indices (zero intermediate copies).
        while hi - lo >= 2 and text[lo] == text[hi - 1] and text[lo] in ("`", "*", "_"):
            lo += 1
            hi -= 1
        if hi - lo == 64:
            cand = text[lo:hi].lower()
            if re.fullmatch(r"[0-9a-f]{64}", cand):
                seen.add(cand)
                continue
        seen.add("")
    return sorted(seen)


def _extract_bound_report(
    raw_txt: str,
    target_diff: str,
    *,
    truncated: bool = False,
    drop_first_line: bool = False,
) -> str:
    if drop_first_line:
        # Discard the mid-line first fragment when the slice did not start right after `\n`
        # (preventing sliced `> ###` blockquotes from losing their `>` prefix).
        raw_txt = raw_txt.split("\n", 1)[1] if "\n" in raw_txt else ""
    unq = "\n".join(ln for ln in raw_txt.splitlines() if not ln.lstrip().startswith(">"))
    heads = list(re.finditer(r"(?m)^\s*###\s+T3\s+预审报告\b", unq))
    if heads:
        # Only evaluate the single newest report section; never revive an older one.
        sec = unq[heads[-1].start():]
    elif truncated:
        return ""
    else:
        sec = unq
    if not re.search(r"建议[：:]\s*\*{0,2}(ACCEPT|REWORK)", sec, re.IGNORECASE):
        return ""
    if target_diff:
        labeled = _extract_labeled_diff_shas(sec)
        if (
            not labeled
            or any(not re.fullmatch(r"[0-9a-f]{64}", s) for s in labeled)
            or set(labeled) != {target_diff}
        ):
            return ""
    return sec


_STDOUT_READ_CHUNK_CHARS = 16 * 1024
_STDOUT_MAX_LINE_CHARS = 8 * 1024 * 1024
_STDOUT_MAX_QUEUED_CHARS = 2 * 1024 * 1024
_STDOUT_MAX_QUEUED_ITEMS = 64
_POST_EXIT_DRAIN_SEC = 0.25
_POST_EXIT_MAX_LINES = 2048


def _iter_agent_stdout_lines(proc: object, *, reader_holder: list[threading.Thread] | None = None):
    """Yield stdout lines with bounded reads/buffering so an exited agent never hangs on a child holding the pipe."""
    stdout = getattr(proc, "stdout", None)
    assert stdout is not None
    poll_fn = getattr(proc, "poll", None)
    if not callable(poll_fn) or not callable(getattr(stdout, "readline", None)):
        for line in stdout:
            yield line
        return

    buf_q: deque[str | None] = deque()
    cond = threading.Condition()
    queued_chars = 0
    consumer_done = False

    def _enqueue(item: str | None) -> bool:
        nonlocal queued_chars
        with cond:
            if item is None:
                if not consumer_done:
                    buf_q.append(None)
                    cond.notify_all()
                return not consumer_done
            item_len = len(item)
            while (
                not consumer_done
                and queued_chars > 0
                and (queued_chars + item_len > _STDOUT_MAX_QUEUED_CHARS or len(buf_q) >= _STDOUT_MAX_QUEUED_ITEMS)
            ):
                cond.wait(timeout=0.1)
            if consumer_done:
                return False
            buf_q.append(item)
            queued_chars += item_len
            cond.notify_all()
            return True

    def _reader() -> None:
        supports_size = True
        parts: list[str] = []
        parts_len = 0
        discarding = False
        try:
            while not consumer_done:
                if supports_size:
                    try:
                        chunk = stdout.readline(_STDOUT_READ_CHUNK_CHARS)
                    except TypeError:
                        supports_size = False
                        chunk = stdout.readline()
                else:
                    chunk = stdout.readline()
                if not chunk:
                    if parts and not discarding:
                        _enqueue("".join(parts))
                    break
                if discarding:
                    if chunk.endswith("\n"):
                        discarding = False
                    continue
                if not parts and chunk.endswith("\n") and len(chunk) <= _STDOUT_MAX_LINE_CHARS:
                    if not _enqueue(chunk):
                        break
                    continue
                rem = _STDOUT_MAX_LINE_CHARS - parts_len
                if len(chunk) <= rem:
                    parts.append(chunk)
                    parts_len += len(chunk)
                    if chunk.endswith("\n"):
                        if not _enqueue("".join(parts)):
                            break
                        parts.clear()
                        parts_len = 0
                else:
                    if rem > 0:
                        parts.append(chunk[:rem])
                    parts.append("\n")
                    if not chunk.endswith("\n"):
                        discarding = True
                    if not _enqueue("".join(parts)):
                        break
                    parts.clear()
                    parts_len = 0
                    err_ev = json.dumps({
                        "type": "error",
                        "message": f"stdout event exceeded {_STDOUT_MAX_LINE_CHARS} chars limit",
                    }) + "\n"
                    if not _enqueue(err_ev):
                        break
        except (OSError, ValueError):
            pass
        finally:
            _enqueue(None)

    reader_t = threading.Thread(target=_reader, daemon=True)
    if reader_holder is not None:
        reader_holder.append(reader_t)
    reader_t.start()
    exited_seen = False
    post_exit_deadline = 0.0
    post_exit_lines = 0
    try:
        while True:
            if not exited_seen and poll_fn() is not None:
                exited_seen = True
                post_exit_deadline = time.monotonic() + _POST_EXIT_DRAIN_SEC
            if exited_seen and post_exit_lines >= _POST_EXIT_MAX_LINES:
                return
            with cond:
                if not buf_q:
                    if exited_seen and time.monotonic() >= post_exit_deadline:
                        return
                    wait_s = min(0.05, max(0.0, post_exit_deadline - time.monotonic())) if exited_seen else 0.05
                    if wait_s > 0.0:
                        cond.wait(timeout=wait_s)
                    if not buf_q:
                        if exited_seen or poll_fn() is not None:
                            return
                        continue
                item = buf_q.popleft()
                if item is not None:
                    queued_chars = max(0, queued_chars - len(item))
                    cond.notify_all()
            if item is None:
                return
            if not exited_seen and poll_fn() is not None:
                exited_seen = True
                post_exit_deadline = time.monotonic() + _POST_EXIT_DRAIN_SEC
            if exited_seen:
                post_exit_lines += 1
            yield item
    finally:
        with cond:
            consumer_done = True
            buf_q.clear()
            queued_chars = 0
            cond.notify_all()


def run_worker(
    *, prompt_file: Path, log_path: Path, runs_path: Path, runs_key: str,
    cwd: Path, model: str, reasoning: str, resume: str | None = None,
    role: str = "worker", fallback_model: str | None = None,
    provider: str | None = None,
    handoff_script: Path | None = None, handoff_target: str | None = None,
    popen: Callable[..., subprocess.Popen] = subprocess.Popen,
) -> int:
    if role not in ROLES:
        raise ConfigError(f"非法角色: {role}")
    cfg = load_config(strict_models=False)
    eff_provider = provider if (provider and provider != "auto") else resolve_provider(cfg)
    if fallback_model == "none":
        resolved_fallback = ""
    elif fallback_model:
        resolved_fallback = validate_model(fallback_model, provider=eff_provider)
    elif eff_provider != "openai" or _is_magpie_slug(model):
        # Magpie routing groups already pool and fallback across upstream accounts.
        resolved_fallback = ""
    else:
        resolved_fallback = validate_model(cfg["standard_model"], provider=eff_provider)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    thread_id = resume
    prompt_text = prompt_file.read_text(encoding="utf-8")
    fallback_from = ""
    fallback_reason = ""
    completed = False
    error = ""
    rc = 1
    run_t0 = time.monotonic()
    run_wall_start = time.time()
    in_tokens = 0
    cached_tokens = 0
    out_tokens = 0
    rsn_tokens = 0
    commands_run = 0
    commands_failed = 0
    policy_rejections = 0
    attempt_model = model
    attempt_effort = reasoning
    nonjson_error_kind = ""
    last_agent_text = ""
    with log_path.open("w", encoding="utf-8") as log:
        try:
            _wait_for_parent_run_entry(runs_path, runs_key)
            update_run(runs_path, runs_key, {"runtimePid": os.getpid(),
                       "runtimeStartedAt": time.strftime("%Y-%m-%d %H:%M:%S")})
            attempt_model = model
            attempt_prompt = prompt_text
            for attempt in range(2):
                completed = False
                oversize_stdout_error = False
                error = ""
                capacity_error = False
                policy_rejections = 0
                commands_run = 0
                commands_failed = 0
                nonjson_error_kind = ""
                last_agent_text = ""
                attempt_effort = align_effort(
                    attempt_model, reasoning, explicit=False, provider=eff_provider
                )
                command = build_command(attempt_model, attempt_effort, resume, provider=eff_provider)
                with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as prompt_stream:
                    prompt_stream.write(attempt_prompt)
                    prompt_stream.flush()
                    prompt_stream.seek(0)
                    update_run(runs_path, runs_key, {"agentLaunching": True})
                    proc = popen(
                        command, cwd=str(cwd), stdin=prompt_stream,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                        encoding="utf-8", errors="replace",
                    )
                    if getattr(proc, "pid", None):
                        update_run(runs_path, runs_key, {"agentPid": proc.pid, "agentLaunching": False,
                                   "agentStartedAt": time.strftime("%Y-%m-%d %H:%M:%S")})
                    assert proc.stdout is not None
                    reader_holder: list[threading.Thread] = []
                    for line in _iter_agent_stdout_lines(proc, reader_holder=reader_holder):
                        log.write(line)
                        log.flush()
                        try:
                            event = json.loads(line)
                        except ValueError:
                            low_nonjson = line.lower()
                            if "blocked by policy" in low_nonjson or "rejected by user approval" in low_nonjson:
                                policy_rejections += 1
                            if line.strip() == CAPACITY_ERROR:
                                error = CAPACITY_ERROR
                                capacity_error = True
                            elif not nonjson_error_kind:
                                cand_ek = _classify_nonjson_error_hint(low_nonjson)
                                if cand_ek:
                                    nonjson_error_kind = cand_ek
                            continue
                        if not isinstance(event, dict):
                            continue
                        ev_type = event.get("type")
                        if ev_type == "thread.started" and event.get("thread_id"):
                            thread_id = str(event["thread_id"])
                            update_run(runs_path, runs_key, {"sessionId": thread_id})
                        elif ev_type == "item.completed":
                            item = event.get("item") or {}
                            if isinstance(item, dict):
                                if item.get("type") == "command_execution":
                                    commands_run += 1
                                    ex_code = item.get("exit_code")
                                    cmd_status = str(item.get("status") or "").lower()
                                    if isinstance(ex_code, int) and ex_code != 0:
                                        commands_failed += 1
                                    cmd_succeeded = (
                                        isinstance(ex_code, int)
                                        and ex_code == 0
                                        and cmd_status not in ("declined", "blocked", "denied", "failed")
                                    )
                                    if not cmd_succeeded:
                                        agg = (
                                            f"{item.get('aggregated_output') or ''} {item.get('error') or ''}"
                                        ).lower()
                                        if cmd_status in ("declined", "blocked", "denied") or any(
                                            tok in agg
                                            for tok in (
                                                "blocked by policy",
                                                "rejected by user approval",
                                                "permission denied",
                                                "access to the path",
                                                "access is denied",
                                                "read-only file system",
                                            )
                                        ):
                                            policy_rejections += 1
                                elif item.get("type") == "agent_message" and isinstance(item.get("text"), str):
                                    last_agent_text = item["text"]
                        elif ev_type == "turn.completed":
                            if not oversize_stdout_error:
                                completed = True
                            usage = event.get("usage") or {}
                            if isinstance(usage, dict):
                                for u_key, target_name in (
                                    ("input_tokens", "in"),
                                    ("cached_input_tokens", "cached"),
                                    ("output_tokens", "out"),
                                    ("reasoning_output_tokens", "rsn"),
                                ):
                                    raw_u = usage.get(u_key)
                                    if isinstance(raw_u, bool):
                                        continue
                                    try:
                                        parsed_u = max(0, int(raw_u)) if raw_u is not None else 0
                                    except (TypeError, ValueError, OverflowError):
                                        parsed_u = 0
                                    if target_name == "in":
                                        in_tokens += parsed_u
                                    elif target_name == "cached":
                                        cached_tokens += parsed_u
                                    elif target_name == "out":
                                        out_tokens += parsed_u
                                    else:
                                        rsn_tokens += parsed_u
                        elif ev_type in ("turn.failed", "error"):
                            completed = False
                            detail = event.get("message") or event.get("error") or event
                            if isinstance(detail, dict):
                                detail = detail.get("message") or detail
                            error = str(detail)
                            if error.startswith("stdout event exceeded "):
                                oversize_stdout_error = True
                            low_err = error.lower()
                            if any(
                                tok in low_err
                                for tok in (
                                    "blocked by policy",
                                    "rejected by user approval",
                                    "permission denied",
                                    "access to the path",
                                    "access is denied",
                                    "read-only file system",
                                )
                            ):
                                policy_rejections += 1
                            capacity_error = capacity_error or error == CAPACITY_ERROR
                    rc = proc.wait()
                    update_run(runs_path, runs_key, {"agentLaunching": False})
                    with suppress(Exception):
                        if not reader_holder or not reader_holder[0].is_alive():
                            proc.stdout.close()
                if (attempt == 0 and capacity_error and not completed
                        and resolved_fallback and resolved_fallback != attempt_model):
                    fallback_from = model
                    fallback_reason = CAPACITY_ERROR
                    attempt_model = resolved_fallback
                    update_run(runs_path, runs_key, {
                        "fallback_from": fallback_from,
                        "fallback_reason": fallback_reason,
                        "model": attempt_model,
                        "model_cfg": attempt_model,
                    })
                    if role == "reviewer":
                        marker = f"[FALLBACK MODEL: {attempt_model}]"
                        attempt_prompt = (
                            f"{marker}\n### T3 预审报告\n\n"
                            "高优先级格式要求：最终报告必须以上述两行原样开头。"
                            "本要求明确取消原任务中任何要求 `### T3 预审报告` 位于第一行的冲突约束。\n\n"
                            f"{prompt_text}"
                        )
                    continue
                break
        except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as exc:
            rc = 1
            completed = False
            error = f"{type(exc).__name__}: {exc}"
            log.write(error + "\n")
        if rc == 0 and not completed and not error:
            error = "Codex exited without a turn.completed event"
        updates = {"status": "completed" if rc == 0 and completed else "failed", "exitCode": rc,
                   "finishedAt": time.strftime("%Y-%m-%d %H:%M:%S")}
        if thread_id:
            updates["sessionId"] = thread_id
        if error:
            updates["error"] = error
        if fallback_from:
            updates["fallback_from"] = fallback_from
            updates["fallback_reason"] = fallback_reason
        update_run(runs_path, runs_key, updates)
        try:
            import dispatch_telemetry

            if not dispatch_telemetry.is_telemetry_disabled():
                run_entry = _read_runs(runs_path).get(runs_key, {})
                d_mode = str(run_entry.get("dispatchMode") or "")
                if not d_mode:
                    try:
                        import dispatch_mode as _dm

                        d_mode = str(_dm.load_mode().get("mode") or "flash-all")
                    except Exception:  # noqa: BLE001
                        d_mode = "flash-all"
                saved_combo_id = str(run_entry.get("comboId") or "").strip()
                if saved_combo_id:
                    eff_combo_id = saved_combo_id
                else:
                    matched = match_active_combo(cfg, d_mode) if d_mode in MODES else None
                    eff_combo_id = matched["id"] if matched else "custom"
                track = "local_card" if str(runs_key).upper().startswith("L") else "gitea"
                err_kind = dispatch_telemetry.classify_error(
                    error,
                    policy_rejections=policy_rejections,
                    exit_code=rc,
                    completed=completed,
                )
                if err_kind in ("no_turn_completed", "exec_failed") and nonjson_error_kind:
                    err_kind = nonjson_error_kind
                fb_err_kind = (
                    dispatch_telemetry.classify_error(
                        fallback_reason,
                        policy_rejections=0,
                        exit_code=1,
                        completed=False,
                    )
                    if fallback_from
                    else "none"
                )
                owner_repo = str(run_entry.get("repo") or "").strip()
                run_ev_payload: dict[str, object] = {
                        "track": track,
                        "task_id": str(runs_key),
                        "role": role,
                        "tier": str(run_entry.get("tier") or "T1"),
                        "dispatch_mode": d_mode,
                        "combo_id": eff_combo_id,
                        "provider": eff_provider,
                        "sandbox_mode": cfg.get("sandbox_mode", "workspace-write"),
                        "model_requested": model,
                        "model_actual": attempt_model,
                        "reasoning": attempt_effort,
                        "is_resume": bool(resume),
                        "auto_review": bool(run_entry.get("autoReview", False)),
                        "status": updates["status"],
                        "exit_code": rc,
                        "duration_sec": round(time.monotonic() - run_t0, 2),
                        "input_tokens": in_tokens,
                        "cached_input_tokens": cached_tokens,
                        "output_tokens": out_tokens,
                        "reasoning_tokens": rsn_tokens,
                        "commands_run": commands_run,
                        "commands_failed": commands_failed,
                        "policy_rejections": policy_rejections,
                        "fallback_from": fallback_from,
                        "fallback_error_kind": fb_err_kind,
                        "error_kind": err_kind,
                }
                if owner_repo:
                    run_ev_payload["project"] = owner_repo
                dispatch_telemetry.record_event(
                    "run_finished",
                    run_ev_payload,
                    cfg=None,
                    cwd=cwd,
                    sync=False,
                    lock_timeout=1.5,
                )
                if role == "reviewer" and rc == 0 and completed:
                    m_rev = re.match(r"^(.+)-review(?:-[ab])?\Z", str(runs_key))
                    if m_rev:
                        base_cid = m_rev.group(1)
                        rep_txt = ""
                        fresh_file_seen = False
                        exp_diff = str(run_entry.get("diff_sha256") or "").strip().lower()
                        if track == "local_card":
                            rep_file = runs_path.parent / "local_cards" / f"{base_cid}-review.md"
                            if rep_file.is_file() and not rep_file.is_symlink():
                                with rep_file.open("rb") as rfh:
                                    rf_st = os.fstat(rfh.fileno())
                                    if rf_st.st_mtime >= run_wall_start - 1.0:
                                        fresh_file_seen = True
                                        rsize = rf_st.st_size
                                        # Only parse contiguous bytes ending at EOF (up to 256 KiB);
                                        # inspect the single preceding byte to know whether the slice
                                        # starts at a true line boundary (`\n`) or mid-line.
                                        file_trunc = rsize > 262144
                                        drop_first = False
                                        if file_trunc:
                                            rfh.seek(rsize - 262144 - 1)
                                            buf = rfh.read(262145)
                                            drop_first = buf[:1] != b"\n"
                                            tail_b = buf[1:]
                                        else:
                                            tail_b = rfh.read(262144)
                                        rep_txt = _extract_bound_report(
                                            tail_b.decode("utf-8", errors="replace"),
                                            exp_diff,
                                            truncated=file_trunc,
                                            drop_first_line=drop_first,
                                        )
                        if not fresh_file_seen and not rep_txt and last_agent_text:
                            agent_trunc = len(last_agent_text) > 65536
                            rep_txt = _extract_bound_report(
                                last_agent_text[-65536:],
                                exp_diff,
                                truncated=agent_trunc,
                                drop_first_line=agent_trunc and last_agent_text[-65537] != "\n",
                            )
                        verdicts = re.findall(r"建议[：:]\s*\*{0,2}(ACCEPT|REWORK)", rep_txt, re.IGNORECASE)
                        if verdicts:
                            verdict_u = verdicts[-1].upper()
                            all_runs = _read_runs(runs_path)
                            w_entry = all_runs.get(base_cid, {})
                            w_tier = str(w_entry.get("tier") or run_entry.get("tier") or "T1")
                            w_role = str(w_entry.get("role") or ("complex" if w_tier == "T3" else "worker"))
                            anchors = len(re.findall(r"[A-Za-z0-9_./-]+:\d+", rep_txt))
                            rev_anchor = str(
                                (exp_diff[:16] if (track == "gitea" and exp_diff) else "")
                                or thread_id
                                or run_entry.get("diff_sha256")
                                or run_entry.get("startedAt")
                                or runs_key
                            )
                            w_combo_id = str(w_entry.get("comboId") or "").strip() or eff_combo_id
                            w_d_mode = str(w_entry.get("dispatchMode") or "").strip() or d_mode
                            rev_owner_repo = str(run_entry.get("repo") or w_entry.get("repo") or "").strip()
                            verdict_payload: dict[str, object] = {
                                    "track": track,
                                    "task_id": base_cid,
                                    "tier": w_tier,
                                    "dispatch_mode": w_d_mode,
                                    "combo_id": w_combo_id,
                                    "verdict": verdict_u,
                                    "worker_model": str(w_entry.get("model") or ""),
                                    "worker_role": w_role,
                                    "reviewer_model": attempt_model,
                                    "anchor_count": anchors,
                            }
                            if exp_diff:
                                verdict_payload["round_key"] = exp_diff[:16]
                            if rev_owner_repo:
                                verdict_payload["project"] = rev_owner_repo
                            dispatch_telemetry.record_event(
                                "review_verdict",
                                verdict_payload,
                                cfg=None,
                                cwd=cwd,
                                sync=False,
                                eid_seed=f"verdict|{track}|{base_cid}|{verdict_u}|{rev_anchor}",
                                lock_timeout=1.5,
                            )
        except Exception:  # noqa: BLE001
            pass
        # Launch automatic review handoff BEFORE any LAN telemetry sync so a slow SMB share never delays dispatch!
        if rc == 0 and completed and role != "reviewer" and handoff_script and handoff_target:
            try:
                handoff_log = runs_path.parent / "auto-handoff.log"
                with handoff_log.open("a", encoding="utf-8") as hlog:
                    ho_kw: dict = {
                        "cwd": str(handoff_script.parent),
                        "stdin": subprocess.DEVNULL,
                        "stdout": hlog,
                        "stderr": subprocess.STDOUT,
                        "close_fds": True,
                    }
                    if os.name == "nt":
                        ho_kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    else:
                        ho_kw["start_new_session"] = True
                    subprocess.Popen(
                        [sys.executable, str(handoff_script), "--auto-handoff", str(handoff_target)],
                        **ho_kw,
                    )
            except OSError as exc:
                log.write(f"[auto-handoff-warn] {exc}\n")
        # Telemetry is already persisted locally; leave LAN sync to explicit/background sync entrypoints
        # so the worker releases `session.log` and exits immediately after terminal status publication.
        return rc if rc != 0 else (0 if completed else 1)


def _cli_default_provider() -> str | None:
    try:
        return resolve_provider(load_config(strict_models=False))
    except ConfigError:
        return None


def _model_arg(value: str) -> str:
    if value == "auto":
        return value
    try:
        return validate_model(value, provider=_cli_default_provider())
    except ConfigError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _fallback_arg(value: str) -> str:
    if value == "none":
        return value
    try:
        return validate_model(value, strict_models=False)
    except ConfigError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Codex dispatch runtime")
    sub = parser.add_subparsers(dest="command", required=True)
    config = sub.add_parser("config")
    config_sub = config.add_subparsers(dest="config_command", required=True)
    config_sub.add_parser("show")
    setter = config_sub.add_parser("set")
    setter.add_argument("--provider", choices=PROVIDERS)
    setter.add_argument("--combo")
    setter.add_argument("--fast-model")
    setter.add_argument("--standard-model")
    setter.add_argument("--strong-model")
    setter.add_argument("--single-model")
    setter.add_argument("--sandbox-mode", choices=("read-only", "workspace-write", "danger-full-access"))
    setter.add_argument("--auto-review", choices=("on", "off"))
    setter.add_argument("--gate-profile", choices=GATE_PROFILES)
    setter.add_argument("--hub-dir")
    setter.add_argument("--mode", choices=MODES)
    setter.add_argument("--role", choices=ROLES)
    setter.add_argument("--model", type=_model_arg)
    setter.add_argument("--reasoning", choices=("auto", *EFFORTS))
    setter.add_argument("--prompt")
    role_prompt_cmd = sub.add_parser("role-prompt")
    role_prompt_cmd.add_argument("--role", choices=ROLES, required=True)
    role_prompt_cmd.add_argument("--mode", choices=MODES, required=True)
    probe_cmd = sub.add_parser("probe")
    probe_cmd.add_argument("--mode", choices=MODES)
    probe_cmd.add_argument("--timeout", type=float, default=45.0)
    run = sub.add_parser("run")
    run.add_argument("--prompt-file", type=Path, required=True)
    run.add_argument("--log", type=Path, required=True)
    run.add_argument("--runs", type=Path, required=True)
    run.add_argument("--runs-key", required=True)
    run.add_argument("--cwd", type=Path, required=True)
    run.add_argument("--model", required=True)
    run.add_argument("--reasoning", required=True)
    run.add_argument("--role", choices=ROLES, default="worker")
    run.add_argument("--resume")
    run.add_argument("--provider")
    run.add_argument("--fallback-model", type=_fallback_arg)
    run.add_argument("--handoff-script", type=Path)
    run.add_argument("--handoff-target")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "role-prompt":
        print(role_prompt(args.role, args.mode))
        return 0
    if args.command == "probe":
        import dispatch_mode
        target_mode = args.mode or dispatch_mode.load_mode()["mode"]
        report = probe_scheme_models(load_config(), target_mode, timeout=args.timeout)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["ok"] else 1
    if args.command == "config":
        if args.config_command == "show":
            print(json.dumps(load_config(), ensure_ascii=False, indent=2))
            return 0
        if args.combo:
            base = load_config(strict_models=False)
            updated = apply_combo_to_config(args.combo, mode=args.mode, base_config=base)
            # Strip unset/default keys when re-saving after combo expansion
            changes = {
                "provider": args.provider or updated.get("provider", "auto"),
                "fast_model": updated["fast_model"],
                "standard_model": updated["standard_model"],
                "strong_model": updated["strong_model"],
                "single_model": updated["single_model"],
                "modes": updated["modes"],
            }
            if args.sandbox_mode:
                changes["sandbox_mode"] = args.sandbox_mode
            if args.auto_review is not None:
                changes["auto_review"] = args.auto_review == "on"
            if args.gate_profile:
                changes["default_gate_profile"] = args.gate_profile
            if args.hub_dir is not None:
                changes["hub_dir"] = args.hub_dir
            print(json.dumps(save_config(changes), ensure_ascii=False, indent=2))
            return 0
        changes = {
            key: value for key, value in {
                "provider": args.provider,
                "fast_model": args.fast_model,
                "standard_model": args.standard_model,
                "strong_model": args.strong_model,
                "single_model": args.single_model,
                "sandbox_mode": args.sandbox_mode,
                "auto_review": (args.auto_review == "on") if args.auto_review is not None else None,
                "default_gate_profile": args.gate_profile,
                "hub_dir": args.hub_dir,
            }.items() if value is not None
        }
        if args.mode or args.role or args.model or args.reasoning or args.prompt is not None:
            role_change = args.model or args.reasoning or args.prompt is not None
            if not (args.mode and args.role and role_change):
                raise ConfigError(
                    "角色配置需要 --mode --role 和 --model/--reasoning/--prompt"
                )
            modes = load_config(strict_models=False)["modes"]
            role = modes.setdefault(args.mode, {}).setdefault(args.role, {})
            if args.model:
                role["model"] = args.model
            if args.reasoning:
                role["reasoning"] = args.reasoning
            if args.prompt is not None:
                role["prompt"] = args.prompt
            changes["modes"] = modes
        if not changes:
            print("config set requires at least one configuration option", file=sys.stderr)
            return 2
        print(json.dumps(save_config(changes), ensure_ascii=False, indent=2))
        return 0
    return run_worker(
        prompt_file=args.prompt_file, log_path=args.log, runs_path=args.runs,
        runs_key=args.runs_key, cwd=args.cwd, model=args.model,
        reasoning=args.reasoning, resume=args.resume, role=args.role,
        fallback_model=args.fallback_model, provider=args.provider,
        handoff_script=args.handoff_script, handoff_target=args.handoff_target,
    )


if __name__ == "__main__":
    raise SystemExit(main())
