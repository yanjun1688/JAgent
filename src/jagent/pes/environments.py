"""环境 = MCP 服务 + 凭据。

PES 里"环境"不再是"被测系统的 URL"，而是**一组可用的外部工具源**：
每个 MCP 服务就是一个环境，凭据决定它能不能用。

存储：`<data>/environments.json`（gitignored）。首次启动时从
`config/mcp.toml` 播种；之后以本文件为准，所以页面上的增删改都能落盘。

凭据**只出现在服务端**，读接口永远返回 `***`。
"""

from __future__ import annotations

import json
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .adapters.mcp import McpServer
from .auth import CredentialStore, ResolvedAuth
from .contracts import McpServerConfig
from .net import is_local_url

MASK = "***"


@dataclass(frozen=True)
class McpEntry:
    name: str
    url: str
    api_key: str = ""
    enabled: bool = True
    note: str = ""
    auth_type: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    credential_id: str = ""
    start_command: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "McpEntry":
        raw_headers = raw.get("headers")
        clean_headers = (
            {str(k).strip(): str(v).strip() for k, v in raw_headers.items() if str(k).strip() and str(v).strip()}
            if isinstance(raw_headers, dict)
            else {}
        )
        return cls(
            name=str(raw.get("name") or ""),
            url=str(raw.get("url") or ""),
            api_key=str(raw.get("api_key") or ""),
            enabled=bool(raw.get("enabled", True)),
            note=str(raw.get("note") or ""),
            auth_type=str(raw.get("auth_type") or ""),
            headers=clean_headers,
            credential_id=str(raw.get("credential_id") or "").strip(),
            start_command=str(raw.get("start_command") or "").strip(),
        )


class EnvironmentStore:
    """MCP 环境的读写。所有写操作都立刻落盘（本地单用户，不做事务）。"""

    def __init__(
        self,
        path: str | Path,
        defaults: tuple[McpServerConfig, ...] = (),
        default_key: str = "",
        credentials: CredentialStore | None = None,
    ) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        #: `.env` 里的共享 key：只用于**展示**"是否已配置"，不落盘。
        self._default_key = default_key
        self._credentials = credentials
        self._entries: list[McpEntry] = []
        if self.path.is_file():
            self._entries = self._read()
        else:
            self._entries = [McpEntry(name=cfg.name, url=cfg.url, note="来自 config/mcp.toml") for cfg in defaults]
            self._write()

    # ------------------------------------------------------------------ io --
    def _read(self) -> list[McpEntry]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        entries = [McpEntry.from_dict(raw) for raw in data.get("servers") or () if isinstance(raw, dict)]
        return [entry for entry in entries if entry.name]

    def _write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"servers": [entry.to_dict() for entry in self._entries]}
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    # --------------------------------------------------------------- read --
    def entries(self) -> list[McpEntry]:
        with self._lock:
            return list(self._entries)

    def enabled(self) -> list[McpEntry]:
        return [entry for entry in self.entries() if entry.enabled and entry.url]

    def _resolve_key(self, entry: McpEntry) -> str:
        if entry.auth_type == "none":
            return ""
        return entry.api_key or self._default_key

    def _resolve_auth(self, entry: McpEntry) -> ResolvedAuth:
        if entry.credential_id and self._credentials is not None:
            return self._credentials.resolve(entry.credential_id) or ResolvedAuth(scheme="none")
        if entry.auth_type == "none":
            return ResolvedAuth(scheme="none")
        key = self._resolve_key(entry)
        if not key:
            return ResolvedAuth(scheme="none")
        if entry.auth_type == "bearer":
            return ResolvedAuth(scheme="bearer", secret=key)
        return ResolvedAuth(scheme="header", header_name="X-api-key", secret=key)

    def credential_usage(self) -> dict[str, list[str]]:
        usage: dict[str, list[str]] = {}
        for entry in self.entries():
            if entry.credential_id:
                usage.setdefault(entry.credential_id, []).append(entry.name)
        return usage

    def servers(self) -> list[McpServer]:
        """给 MCP 发现用的启用清单（凭据在此处解析，不出服务端）。

        单条没有自己的 key 时回落到 `.env` 的共享 key——**热重载也走这条路**，
        否则一次环境启停就会把共享 key 弄丢，全部 MCP 工具报 Missing X-api-key。
        `auth_type == "none"` 时明确不发送任何凭据。
        """
        return [
            McpServer(
                name=entry.name,
                url=entry.url,
                api_key=self._resolve_key(entry),
                auth_type=entry.auth_type,
                headers=tuple(entry.headers.items()),
                resolved_auth=self._resolve_auth(entry),
            )
            for entry in self.enabled()
        ]

    def _status(self, entry: McpEntry) -> str:
        if not entry.enabled:
            return "disabled"
        if not entry.url.startswith(("http://", "https://")):
            return "invalid"
        return "active"

    def rows(self) -> list[dict[str, Any]]:
        """前端 `EnvironmentRow[]`（凭据永远 `***`）。"""
        rows: list[dict[str, Any]] = []
        for entry in self.entries():
            status = self._status(entry)
            auth = self._resolve_auth(entry)
            configured = bool(auth.secret)
            row: dict[str, Any] = {
                "env_id": entry.name,
                "name": entry.name,
                "base_url": entry.url,
                "auth": {
                    "type": auth.scheme
                    if entry.credential_id
                    else (entry.auth_type or ("bearer" if configured else "none")),
                    "value": MASK if configured else "",
                },
                "note": entry.note,
                "status": status,
                "is_local": is_local_url(entry.url),
            }
            if entry.credential_id:
                row["credential_id"] = entry.credential_id
            if entry.headers:
                row["headers"] = dict(entry.headers)
            if entry.start_command:
                row["start_command"] = entry.start_command
            if status == "invalid":
                row["reason"] = "url 必须是 http(s):// 开头"
            rows.append(row)
        return rows

    def get(self, env_id: str) -> McpEntry | None:
        with self._lock:
            for entry in self._entries:
                if entry.name == env_id:
                    return entry
        return None

    def server_of(self, env_id: str) -> McpServer | None:
        entry = self.get(env_id)
        if entry is None:
            return None
        return McpServer(
            name=entry.name,
            url=entry.url,
            api_key=self._resolve_key(entry),
            auth_type=entry.auth_type,
            headers=tuple(entry.headers.items()),
            resolved_auth=self._resolve_auth(entry),
        )

    def row_of(self, env_id: str) -> dict[str, Any] | None:
        for row in self.rows():
            if row["env_id"] == env_id:
                return row
        return None

    def active(self) -> str | None:
        """前端只接受单个 active。

        PES 的语义是"所有启用的 MCP 服务同时生效"，没有"唯一激活环境"；
        所以仅在**恰好一个**启用时返回它，否则如实返回 `None`（不谎报其一）。
        """
        enabled = sorted(entry.name for entry in self.enabled())
        return enabled[0] if len(enabled) == 1 else None

    # -------------------------------------------------------------- write --
    def upsert(
        self,
        *,
        env_id: str,
        name: str,
        url: str,
        api_key: str | None = None,
        note: str | None = None,
        enabled: bool | None = None,
        auth_type: str | None = None,
        headers: dict[str, str] | None = None,
        credential_id: str | None = None,
        start_command: str | None = None,
    ) -> None:
        key = (env_id or name).strip()
        if not key:
            raise ValueError("env_id 不能为空")
        sanitized_headers = (
            {str(k).strip(): str(v).strip() for k, v in headers.items() if str(k).strip() and str(v).strip()}
            if headers is not None
            else None
        )
        with self._lock:
            for index, entry in enumerate(self._entries):
                if entry.name != key:
                    continue
                next_cred = entry.credential_id if credential_id is None else credential_id.strip()
                next_auth = entry.auth_type if auth_type is None else auth_type
                next_key = (
                    ""
                    if (next_cred or next_auth == "none")
                    else (entry.api_key if api_key in (None, "", MASK) else api_key)
                )
                self._entries[index] = McpEntry(
                    name=key,
                    url=url.strip() or entry.url,
                    # 空字符串 = 不改凭据；`***` = 前端回传的掩码，也不改。
                    api_key=next_key,
                    enabled=entry.enabled if enabled is None else enabled,
                    note=entry.note if note is None else note,
                    auth_type=next_auth,
                    headers=entry.headers if sanitized_headers is None else sanitized_headers,
                    credential_id=next_cred,
                    start_command=entry.start_command if start_command is None else start_command.strip(),
                )
                self._write()
                return
            next_cred = (credential_id or "").strip()
            next_auth = auth_type or ""
            next_key = "" if (next_cred or next_auth == "none" or api_key in (None, MASK)) else api_key
            self._entries.append(
                McpEntry(
                    name=key,
                    url=url.strip(),
                    api_key=next_key,
                    enabled=True if enabled is None else enabled,
                    note=note or "",
                    auth_type=next_auth,
                    headers=sanitized_headers or {},
                    credential_id=next_cred,
                    start_command=(start_command or "").strip(),
                )
            )
            self._write()

    def delete(self, env_id: str) -> bool:
        with self._lock:
            before = len(self._entries)
            self._entries = [entry for entry in self._entries if entry.name != env_id]
            if len(self._entries) == before:
                return False
            self._write()
            return True

    def set_enabled(self, env_id: str, enabled: bool) -> bool:
        with self._lock:
            for index, entry in enumerate(self._entries):
                if entry.name != env_id:
                    continue
                self._entries[index] = McpEntry(
                    name=entry.name,
                    url=entry.url,
                    api_key=entry.api_key,
                    enabled=enabled,
                    note=entry.note,
                    auth_type=entry.auth_type,
                    headers=entry.headers,
                    credential_id=entry.credential_id,
                    start_command=entry.start_command,
                )
                self._write()
                return True
            return False

    def disable_all(self) -> None:
        with self._lock:
            self._entries = [
                McpEntry(
                    name=e.name,
                    url=e.url,
                    api_key=e.api_key,
                    enabled=False,
                    note=e.note,
                    auth_type=e.auth_type,
                    headers=e.headers,
                    credential_id=e.credential_id,
                    start_command=e.start_command,
                )
                for e in self._entries
            ]
            self._write()
