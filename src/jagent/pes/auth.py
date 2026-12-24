"""共享 MCP 凭据库与统一鉴权注入器（CredentialStore + apply_auth）。

职责：
1. 集中管理外部工具凭据（Bearer / Header / Query / Basic / 环境变量引用），
   落盘 `<data>/credentials.json`，读接口永远只返回脱敏掩码 `***`。
2. `apply_auth(url, headers, auth)` 统一注入请求头或 URL 查询参数，
   让 MCPClient 及后续外部适配器无需各自硬编码鉴权分支。
"""

from __future__ import annotations

import base64
import json
import os
import threading
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

MASK = "***"
VALID_SCHEMES = frozenset({"none", "bearer", "header", "query", "basic"})


@dataclass(frozen=True)
class ResolvedAuth:
    """解析后的可执行鉴权载荷（仅在服务端内存中流转，不出 HTTP 读接口）。"""

    scheme: str = "none"
    secret: str = ""
    header_name: str = ""
    param_name: str = ""
    username: str = ""


def apply_auth(
    url: str,
    headers: Mapping[str, str],
    auth: ResolvedAuth | None,
) -> tuple[str, dict[str, str]]:
    """把已解析的鉴权注入到目标 URL 与请求头中，返回新副本。"""
    out_headers = dict(headers)
    if auth is None or auth.scheme == "none" or not auth.secret:
        return url, out_headers

    scheme = auth.scheme.strip().lower()
    if scheme == "bearer":
        out_headers["Authorization"] = f"Bearer {auth.secret}"
        return url, out_headers

    if scheme == "header":
        header_name = auth.header_name.strip() or "X-api-key"
        out_headers[header_name] = auth.secret
        return url, out_headers

    if scheme == "basic":
        raw = f"{auth.username}:{auth.secret}".encode()
        encoded = base64.b64encode(raw).decode("ascii")
        out_headers["Authorization"] = f"Basic {encoded}"
        return url, out_headers

    if scheme == "query":
        param_name = auth.param_name.strip() or "key"
        parts = urlsplit(url)
        pairs = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != param_name]
        pairs.append((param_name, auth.secret))
        new_url = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(pairs), parts.fragment))
        return new_url, out_headers

    return url, out_headers


@dataclass(frozen=True)
class CredentialEntry:
    cred_id: str
    name: str
    scheme: str
    secret: str = ""
    env_ref: str = ""
    header_name: str = ""
    param_name: str = ""
    username: str = ""
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> CredentialEntry:
        scheme = str(raw.get("scheme") or "bearer").strip().lower()
        if scheme not in VALID_SCHEMES:
            scheme = "bearer"
        return cls(
            cred_id=str(raw.get("cred_id") or "").strip(),
            name=str(raw.get("name") or "").strip(),
            scheme=scheme,
            secret=str(raw.get("secret") or ""),
            env_ref=str(raw.get("env_ref") or "").strip(),
            header_name=str(raw.get("header_name") or "").strip(),
            param_name=str(raw.get("param_name") or "").strip(),
            username=str(raw.get("username") or "").strip(),
            note=str(raw.get("note") or ""),
        )


class CredentialStore:
    """共享凭据库：支持直填密文与 `.env` 变量引用，原子落盘。"""

    def __init__(self, path: str | Path, env: Mapping[str, str] | None = None) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self._env = dict(env) if env is not None else dict(os.environ)
        self._entries: list[CredentialEntry] = []
        if self.path.is_file():
            self._entries = self._read()
        else:
            if str(self._env.get("JAGENT_MCP_API_KEY") or "").strip():
                self._entries = [
                    CredentialEntry(
                        cred_id="fuyao_default",
                        name="同花顺共享凭据 (.env)",
                        scheme="header",
                        env_ref="JAGENT_MCP_API_KEY",
                        header_name="X-api-key",
                        note="自动从 .env JAGENT_MCP_API_KEY 播种",
                    )
                ]
            self._write()

    def _read(self) -> list[CredentialEntry]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        entries = [CredentialEntry.from_dict(raw) for raw in data.get("credentials") or () if isinstance(raw, dict)]
        return [e for e in entries if e.cred_id]

    def _write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"credentials": [e.to_dict() for e in self._entries]}
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def entries(self) -> list[CredentialEntry]:
        with self._lock:
            return list(self._entries)

    def get(self, cred_id: str) -> CredentialEntry | None:
        with self._lock:
            for entry in self._entries:
                if entry.cred_id == cred_id:
                    return entry
        return None

    def _secret_of(self, entry: CredentialEntry) -> str:
        if entry.env_ref:
            return str(self._env.get(entry.env_ref) or "").strip()
        return entry.secret

    def resolve(self, cred_id: str) -> ResolvedAuth | None:
        entry = self.get(cred_id)
        if entry is None:
            return None
        return ResolvedAuth(
            scheme=entry.scheme,
            secret=self._secret_of(entry),
            header_name=entry.header_name,
            param_name=entry.param_name,
            username=entry.username,
        )

    def _to_row(self, entry: CredentialEntry, usage_map: Mapping[str, list[str]] | None) -> dict[str, Any]:
        configured = bool(self._secret_of(entry))
        return {
            "cred_id": entry.cred_id,
            "name": entry.name or entry.cred_id,
            "scheme": entry.scheme,
            "env_ref": entry.env_ref,
            "header_name": entry.header_name,
            "param_name": entry.param_name,
            "username": entry.username,
            "note": entry.note,
            "configured": configured,
            "secret_mask": MASK if configured else "",
            "used_by": list((usage_map or {}).get(entry.cred_id, ())),
        }

    def rows(self, usage_map: Mapping[str, list[str]] | None = None) -> list[dict[str, Any]]:
        return [self._to_row(entry, usage_map) for entry in self.entries()]

    def row_of(self, cred_id: str, usage_map: Mapping[str, list[str]] | None = None) -> dict[str, Any] | None:
        entry = self.get(cred_id)
        return self._to_row(entry, usage_map) if entry is not None else None

    def upsert(
        self,
        *,
        cred_id: str,
        name: str = "",
        scheme: str = "bearer",
        secret: str | None = None,
        env_ref: str | None = None,
        header_name: str | None = None,
        param_name: str | None = None,
        username: str | None = None,
        note: str | None = None,
    ) -> None:
        key = cred_id.strip()
        if not key:
            raise ValueError("cred_id 不能为空")
        clean_scheme = scheme.strip().lower()
        if clean_scheme not in VALID_SCHEMES:
            raise ValueError(f"不支持的鉴权方案：{scheme}")
        with self._lock:
            for idx, entry in enumerate(self._entries):
                if entry.cred_id != key:
                    continue
                next_env = entry.env_ref if env_ref is None else env_ref.strip()
                if next_env:
                    next_secret = ""
                elif secret in (None, "", MASK):
                    next_secret = entry.secret
                else:
                    next_secret = secret
                self._entries[idx] = CredentialEntry(
                    cred_id=key,
                    name=(name or entry.name or key).strip(),
                    scheme=clean_scheme,
                    secret=next_secret,
                    env_ref=next_env,
                    header_name=entry.header_name if header_name is None else header_name.strip(),
                    param_name=entry.param_name if param_name is None else param_name.strip(),
                    username=entry.username if username is None else username.strip(),
                    note=entry.note if note is None else note,
                )
                self._write()
                return
            clean_env = (env_ref or "").strip()
            clean_secret = "" if (clean_env or secret in (None, MASK)) else str(secret)
            self._entries.append(
                CredentialEntry(
                    cred_id=key,
                    name=(name or key).strip(),
                    scheme=clean_scheme,
                    secret=clean_secret,
                    env_ref=clean_env,
                    header_name=(header_name or "").strip(),
                    param_name=(param_name or "").strip(),
                    username=(username or "").strip(),
                    note=note or "",
                )
            )
            self._write()

    def delete(self, cred_id: str) -> bool:
        with self._lock:
            before = len(self._entries)
            self._entries = [e for e in self._entries if e.cred_id != cred_id]
            if len(self._entries) == before:
                return False
            self._write()
            return True
