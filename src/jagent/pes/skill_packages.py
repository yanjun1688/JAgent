"""SKILL.md 解析、静态安全扫描与目录包读写工具。

遵循 Agent Skills (SKILL.md + scripts/) 开放规范：
- 仅解析 YAML frontmatter 与 Markdown 正文，不执行任何内嵌脚本；
- 对脚本与指令做静态高危模式扫描并生成风险提示；
- 严格校验路径遍历、扩展名白名单、单文件 256KB 与文件数量上限。
"""

from __future__ import annotations

import ipaddress
import re
import shutil
import socket
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import yaml

MAX_SKILL_FILE_BYTES = 256 * 1024
MAX_SKILL_BUNDLE_FILES = 20
URL_FETCH_TIMEOUT_SEC = 10
ALLOWED_SCRIPT_SUFFIXES: frozenset[str] = frozenset(
    {".py", ".sh", ".ps1", ".js", ".ts", ".json", ".yaml", ".yml", ".txt", ".md"}
)

_FRONTMATTER_RE = re.compile(r"\A\ufeff?\s*---\r?\n(.*?)\r?\n---(?:\r?\n|\Z)(.*)\Z", re.DOTALL)
_HEADING_RE = re.compile(r"^\s*#\s+(.+?)\s*$", re.MULTILINE)
_EXPLICIT_SKILL_RE = re.compile(r"(?:^|\s)/([a-zA-Z0-9][a-zA-Z0-9_-]{0,47})(?=\s|$)")

_RISK_RULES: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    (
        "shell_exec",
        "检测到进程或命令执行调用",
        re.compile(r"\b(subprocess|os\.system|os\.popen|Popen|exec\(|eval\()\b"),
    ),
    (
        "network_fetch",
        "检测到网络请求调用",
        re.compile(r"\b(urllib|requests|httpx|curl|wget|Invoke-WebRequest|socket\.)\b"),
    ),
    (
        "sensitive_path",
        "检测到敏感路径或凭据引用",
        re.compile(r"(\.ssh|\.aws|\.env|/etc/passwd|id_rsa|credentials)", re.IGNORECASE),
    ),
    (
        "pipe_shell",
        "检测到管道远程脚本执行模式",
        re.compile(r"(curl|wget)[^\n|]*\|\s*(sh|bash|pwsh|powershell)", re.IGNORECASE),
    ),
    (
        "destructive_fs",
        "检测到递归删除文件指令",
        re.compile(r"\b(rm\s+-rf|shutil\.rmtree|Remove-Item\s+-Recurse)\b", re.IGNORECASE),
    ),
    ("dynamic_import", "检测到动态模块导入", re.compile(r"\b__import__\s*\(")),
)

_RISK_LABELS: dict[str, str] = {code: label for code, label, _ in _RISK_RULES}


def sanitize_skill_id(raw: str) -> str:
    """将任意技能名或 ID 清洗为安全的单段目录名（仅含 a-z0-9_-）。"""
    slug = re.sub(r"[^a-z0-9_-]+", "-", raw.strip().lower())
    slug = re.sub(r"-{2,}", "-", slug).strip("-_")
    return (slug or "skill")[:48]


def extract_explicit_skill(query: str) -> str | None:
    """提取用户消息中的显式 `/skill-name` 激活指令。"""
    match = _EXPLICIT_SKILL_RE.search(query or "")
    if not match:
        return None
    return sanitize_skill_id(match.group(1))


def _coerce_str_list(raw: Any, *, max_len: int = 64, limit: int = 16) -> tuple[str, ...]:
    if raw is None:
        return ()
    if isinstance(raw, str):
        items = [part.strip() for part in re.split(r"[\s,]+", raw) if part.strip()]
    elif isinstance(raw, (list, tuple)):
        items = [str(item).strip() for item in raw if str(item).strip()]
    else:
        return ()
    seen: list[str] = []
    for item in items:
        clipped = item[:max_len]
        if clipped and clipped not in seen:
            seen.append(clipped)
        if len(seen) >= limit:
            break
    return tuple(seen)


def _fallback_description(body: str) -> str:
    for line in body.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("```"):
            continue
        return stripped[:240]
    return ""


def parse_skill_markdown(raw_md: str) -> dict[str, Any]:
    """解析标准 SKILL.md（YAML frontmatter + Markdown 正文）。"""
    if not isinstance(raw_md, str) or not raw_md.strip():
        raise ValueError("SKILL.md 内容不能为空")
    raw_bytes = raw_md.encode("utf-8")
    if len(raw_bytes) > MAX_SKILL_FILE_BYTES:
        raise ValueError(f"SKILL.md 超过大小上限 ({MAX_SKILL_FILE_BYTES} 字节)")

    meta: dict[str, Any] = {}
    body = raw_md.lstrip("\ufeff").strip()
    matched = _FRONTMATTER_RE.match(raw_md)
    if matched:
        fm_raw, body_raw = matched.group(1), matched.group(2)
        try:
            loaded = yaml.safe_load(fm_raw)
        except yaml.YAMLError as exc:
            raise ValueError(f"SKILL.md frontmatter YAML 解析失败: {exc}") from exc
        if loaded is not None:
            if not isinstance(loaded, dict):
                raise ValueError("SKILL.md frontmatter 必须是键值映射")
            meta = loaded
        body = body_raw.strip()

    heading = _HEADING_RE.search(body)
    name = str(meta.get("name") or (heading.group(1) if heading else "") or "untitled-skill").strip()[:64]
    description = str(meta.get("description") or _fallback_description(body) or name).strip()[:240]
    version = str(meta.get("version") or "1.0.0").strip()[:32] or "1.0.0"
    triggers = _coerce_str_list(meta.get("triggers"), max_len=40, limit=12)
    caps_raw = meta.get("allowed-tools") or meta.get("allowed_tools") or meta.get("recommended_capabilities")
    recommended_capabilities = _coerce_str_list(caps_raw, max_len=64, limit=16)
    prompt_template = str(meta.get("prompt_template") or "").strip()[:1000]
    instructions = (body or description or name)[:12000]
    return {
        "name": name,
        "description": description,
        "version": version,
        "triggers": triggers,
        "recommended_capabilities": recommended_capabilities,
        "prompt_template": prompt_template,
        "instructions": instructions,
    }


def scan_skill_risks(raw_md: str, scripts: dict[str, str] | None = None) -> tuple[str, ...]:
    """对 SKILL.md 与附带脚本做静态安全扫描，返回风险提示元组。"""
    warnings: list[str] = []
    targets: list[tuple[str, str]] = [("SKILL.md", raw_md)]
    for rel_path, content in sorted((scripts or {}).items()):
        targets.append((rel_path, content))

    for target_name, content in targets:
        found_codes: list[str] = []
        for code, _label, pattern in _RISK_RULES:
            if pattern.search(content):
                found_codes.append(code)
        for code in found_codes:
            msg = f"{target_name}: {_RISK_LABELS[code]} ({code})"
            if msg not in warnings:
                warnings.append(msg)
    return tuple(warnings)


def validate_script_map(scripts: dict[str, str] | None) -> dict[str, str]:
    """校验 scripts 映射的相对路径、扩展名白名单、文件数与单文件大小上限。"""
    if not scripts:
        return {}
    if len(scripts) > MAX_SKILL_BUNDLE_FILES:
        raise ValueError(f"附带脚本数量超过上限 ({MAX_SKILL_BUNDLE_FILES})")
    cleaned: dict[str, str] = {}
    for raw_rel, content in scripts.items():
        norm = raw_rel.replace("\\", "/").strip("/")
        parts = [p for p in norm.split("/") if p]
        if not parts or ".." in parts or "." in parts:
            raise ValueError(f"非法脚本路径: {raw_rel!r}")
        if parts[0] != "scripts":
            parts = ["scripts", *parts]
        rel = "/".join(parts)
        suffix = Path(rel).suffix.lower()
        if suffix not in ALLOWED_SCRIPT_SUFFIXES:
            raise ValueError(f"不支持的脚本扩展名 {suffix or '(无)'}: {rel}")
        if len(content.encode("utf-8")) > MAX_SKILL_FILE_BYTES:
            raise ValueError(f"脚本 {rel} 超过大小上限 ({MAX_SKILL_FILE_BYTES} 字节)")
        cleaned[rel] = content
    return cleaned


def collect_local_skill_package(dir_path: str | Path) -> tuple[str, dict[str, str], str]:
    """从本地目录读取 SKILL.md 与可选 scripts/，防符号链接越界。"""
    root = Path(dir_path).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"本地技能目录不存在: {dir_path}")
    skill_md_path = root / "SKILL.md"
    if not skill_md_path.is_file() or not skill_md_path.resolve().is_relative_to(root):
        raise ValueError(f"目录中缺少合法的 SKILL.md: {root}")
    if skill_md_path.stat().st_size > MAX_SKILL_FILE_BYTES:
        raise ValueError(f"SKILL.md 超过大小上限 ({MAX_SKILL_FILE_BYTES} 字节)")
    raw_md = skill_md_path.read_text(encoding="utf-8")

    scripts: dict[str, str] = {}
    scripts_dir = root / "scripts"
    if scripts_dir.is_dir() and scripts_dir.resolve().is_relative_to(root):
        for file_path in sorted(scripts_dir.rglob("*")):
            if not file_path.is_file():
                continue
            resolved = file_path.resolve()
            if not resolved.is_relative_to(root):
                raise ValueError(f"检测到越界符号链接脚本: {file_path}")
            if len(scripts) >= MAX_SKILL_BUNDLE_FILES:
                raise ValueError(f"附带脚本数量超过上限 ({MAX_SKILL_BUNDLE_FILES})")
            if resolved.stat().st_size > MAX_SKILL_FILE_BYTES:
                raise ValueError(f"脚本 {file_path.name} 超过大小上限 ({MAX_SKILL_FILE_BYTES} 字节)")
            if file_path.suffix.lower() not in ALLOWED_SCRIPT_SUFFIXES:
                continue
            rel = file_path.relative_to(root).as_posix()
            scripts[rel] = resolved.read_text(encoding="utf-8")
    return raw_md, validate_script_map(scripts), str(root)


_STDLIB_URLOPEN = urllib.request.urlopen


def _is_disallowed_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified


def _assert_safe_public_url(raw_url: str) -> str:
    cleaned = raw_url.strip()
    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or not parsed.hostname:
        raise ValueError("仅支持有效的 http:// 或 https:// URL")
    host = parsed.hostname.strip().lower()
    if host in {"localhost", "localhost.localdomain"} or host.endswith((".local", ".internal", ".localhost")):
        raise ValueError(f"禁止访问本地或内网地址: {host}")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        if _is_disallowed_ip(ip):
            raise ValueError(f"禁止访问内网或回环地址: {host}")
        return cleaned
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        return cleaned
    for info in infos:
        addr = info[4][0]
        if not isinstance(addr, str):
            continue
        try:
            resolved_ip = ipaddress.ip_address(addr.split("%", 1)[0])
        except ValueError:
            continue
        if _is_disallowed_ip(resolved_ip):
            raise ValueError(f"域名 {host} 解析到受限内网地址")
    return cleaned


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        _assert_safe_public_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_skill_markdown_from_url(url: str) -> str:
    """从 http(s) URL 拉取 SKILL.md 文本，限制超时、禁止内网 SSRF 与重定向越界。"""
    safe_url = _assert_safe_public_url(url)
    req = urllib.request.Request(  # noqa: S310
        safe_url,
        headers={"User-Agent": "JAgent-SkillImporter/1.0", "Accept": "text/markdown, text/plain, */*"},
    )
    if urllib.request.urlopen is _STDLIB_URLOPEN:
        opener = urllib.request.build_opener(_SafeRedirectHandler())
        cm = opener.open(req, timeout=URL_FETCH_TIMEOUT_SEC)
    else:
        cm = urllib.request.urlopen(req, timeout=URL_FETCH_TIMEOUT_SEC)  # noqa: S310
    with cm as resp:
        final_url = str(getattr(resp, "geturl", lambda: "")() or "")
        if final_url:
            _assert_safe_public_url(final_url)
        data: bytes = bytes(resp.read(MAX_SKILL_FILE_BYTES + 1))
    if len(data) > MAX_SKILL_FILE_BYTES:
        raise ValueError(f"远程 SKILL.md 超过大小上限 ({MAX_SKILL_FILE_BYTES} 字节)")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("远程 SKILL.md 不是有效的 UTF-8 文本") from exc


def write_skill_package_dir(package_dir: Path, raw_md: str, scripts: dict[str, str]) -> None:
    """将 SKILL.md 与 scripts/ 写入技能包目录。"""
    pkg_root = package_dir.resolve()
    targets: list[tuple[Path, str]] = []
    for rel, content in scripts.items():
        target = (pkg_root / rel).resolve()
        if not target.is_relative_to(pkg_root):
            raise ValueError(f"非法脚本写入路径: {rel}")
        targets.append((target, content))
    if package_dir.exists():
        shutil.rmtree(package_dir)
    package_dir.mkdir(parents=True, exist_ok=True)
    (package_dir / "SKILL.md").write_text(raw_md, encoding="utf-8")
    for target, content in targets:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def stage_skill_scripts_to_workspace(
    package_dir: Path,
    safe_id: str,
    workspace: Path,
) -> list[str]:
    """将技能包中的 scripts/ 只读复制到任务隔离工作区 `skill_scripts/<safe_id>/`。"""
    scripts_src = package_dir / "scripts"
    if not scripts_src.is_dir():
        return []
    staged: list[str] = []
    dest_base = (workspace / "skill_scripts" / safe_id / "scripts").resolve()
    ws_root = workspace.resolve()
    if not dest_base.is_relative_to(ws_root):
        return []
    scripts_root = scripts_src.resolve()
    for src_file in sorted(scripts_src.rglob("*")):
        if src_file.is_symlink() or not src_file.is_file():
            continue
        src_resolved = src_file.resolve()
        if not src_resolved.is_relative_to(scripts_root):
            continue
        rel = src_resolved.relative_to(scripts_root)
        target = (dest_base / rel).resolve()
        if not target.is_relative_to(dest_base):
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src_resolved, target)
        staged.append(target.relative_to(ws_root).as_posix())
    return staged
