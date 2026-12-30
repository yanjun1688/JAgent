"""BYO-LLM 模型配置中心：多提供商持久化、密钥脱敏、连通性探测与运行时热切换。"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .model import (
    API_KEY_ENVS,
    BASE_URL_ENVS,
    DEFAULT_MAX_TOKENS,
    DEFAULT_TIMEOUT_S,
    MODEL_ENVS,
    OpenAICompatibleModel,
    from_env,
)
from .ports import ModelUnavailable

VALID_PROVIDER_TYPES = frozenset({"openai", "anthropic", "gemini", "deepseek", "ollama", "custom"})


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _mask_key(secret: str) -> str:
    clean = secret.strip()
    if not clean:
        return ""
    if len(clean) <= 8:
        return "***"
    return f"{clean[:3]}***{clean[-4:]}"


def _redact(text: str, secret: str) -> str:
    if not secret or not text:
        return text
    return text.replace(secret, "***")


def _first_env(env: Mapping[str, str], keys: tuple[str, ...]) -> str:
    for key in keys:
        val = str(env.get(key) or "").strip()
        if val:
            return val
    return ""


@dataclass(frozen=True)
class LlmProviderEntry:
    id: str
    name: str
    provider_type: str
    base_url: str
    api_key: str
    model: str
    max_tokens: int = DEFAULT_MAX_TOKENS
    timeout_s: float = DEFAULT_TIMEOUT_S
    tiered_thinking: bool = True
    is_default: bool = False
    updated_at: str = ""

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "provider_type": self.provider_type,
            "base_url": self.base_url,
            "model": self.model,
            "max_tokens": self.max_tokens,
            "timeout_s": self.timeout_s,
            "tiered_thinking": self.tiered_thinking,
            "is_default": self.is_default,
            "has_key": bool(self.api_key.strip()),
            "key_hint": _mask_key(self.api_key),
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> LlmProviderEntry:
        ptype = str(raw.get("provider_type") or "custom").strip().lower()
        if ptype not in VALID_PROVIDER_TYPES:
            ptype = "custom"
        return cls(
            id=str(raw.get("id") or "").strip(),
            name=str(raw.get("name") or "").strip() or "Unnamed LLM",
            provider_type=ptype,
            base_url=str(raw.get("base_url") or "").strip().rstrip("/"),
            api_key=str(raw.get("api_key") or "").strip(),
            model=str(raw.get("model") or "").strip(),
            max_tokens=max(1, int(raw.get("max_tokens") or DEFAULT_MAX_TOKENS)),
            timeout_s=max(1.0, float(raw.get("timeout_s") or DEFAULT_TIMEOUT_S)),
            tiered_thinking=bool(raw.get("tiered_thinking", True)),
            is_default=bool(raw.get("is_default", False)),
            updated_at=str(raw.get("updated_at") or ""),
        )


class LlmProviderStore:
    """线程安全的 BYO-LLM 提供商存储（原子落盘，密钥永不回传前端）。"""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self._entries: list[LlmProviderEntry] = self._load()

    def _load(self) -> list[LlmProviderEntry]:
        if not self.path.is_file():
            return []
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        if not isinstance(raw, list):
            return []
        out: list[LlmProviderEntry] = []
        for item in raw:
            if isinstance(item, Mapping):
                entry = LlmProviderEntry.from_dict(item)
                if entry.id and entry.base_url and entry.model:
                    out.append(entry)
        return out

    def _save_unlocked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = [asdict(item) for item in self._entries]
        tmp = self.path.parent / f".{self.path.name}.{uuid.uuid4().hex}.tmp"
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def seed_from_env(self, env: Mapping[str, str]) -> LlmProviderEntry | None:
        """若存储为空且环境已配好 LLM_*，自动播种为默认提供商。"""
        with self._lock:
            if self._entries:
                return None
            base_url = _first_env(env, BASE_URL_ENVS).rstrip("/")
            api_key = _first_env(env, API_KEY_ENVS)
            model = _first_env(env, MODEL_ENVS)
            if not (base_url and api_key and model):
                return None
            ptype = "deepseek" if "deepseek" in base_url.lower() else "custom"
            built = from_env(dict(env))
            timeout_s = built.timeout_s if built is not None else DEFAULT_TIMEOUT_S
            max_tokens = built.max_tokens if built is not None else DEFAULT_MAX_TOKENS
            entry = LlmProviderEntry(
                id="env_default",
                name=f"环境变量默认 ({model})",
                provider_type=ptype,
                base_url=base_url,
                api_key=api_key,
                model=model,
                max_tokens=max_tokens,
                timeout_s=timeout_s,
                tiered_thinking=True,
                is_default=True,
                updated_at=_utc_now(),
            )
            self._entries.append(entry)
            self._save_unlocked()
            return entry

    def list_providers(self) -> list[LlmProviderEntry]:
        with self._lock:
            return list(self._entries)

    def get(self, provider_id: str) -> LlmProviderEntry | None:
        key = provider_id.strip()
        with self._lock:
            return next((e for e in self._entries if e.id == key), None)

    def get_default(self) -> LlmProviderEntry | None:
        with self._lock:
            for item in self._entries:
                if item.is_default:
                    return item
            return self._entries[0] if self._entries else None

    def upsert(self, data: Mapping[str, Any]) -> LlmProviderEntry:
        pid = str(data.get("id") or "").strip() or f"llm_{uuid.uuid4().hex[:8]}"
        name = str(data.get("name") or "").strip()
        base_url = str(data.get("base_url") or "").strip().rstrip("/")
        model = str(data.get("model") or "").strip()
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("base_url 必须以 http:// 或 https:// 开头")
        if not model:
            raise ValueError("model 不能为空")
        ptype = str(data.get("provider_type") or "custom").strip().lower()
        if ptype not in VALID_PROVIDER_TYPES:
            raise ValueError(f"不支持的 provider_type: {ptype}")

        with self._lock:
            existing = next((e for e in self._entries if e.id == pid), None)
            api_key = str(data.get("api_key") or "").strip()
            if not api_key and existing is not None:
                api_key = existing.api_key
            if not api_key and ptype != "ollama":
                raise ValueError("api_key 不能为空（本地 Ollama 可留空）")

            make_default = bool(data.get("is_default", existing.is_default if existing else not self._entries))
            entry = LlmProviderEntry(
                id=pid,
                name=name or f"{ptype}:{model}",
                provider_type=ptype,
                base_url=base_url,
                api_key=api_key or "ollama",
                model=model,
                max_tokens=max(64, int(data.get("max_tokens") or DEFAULT_MAX_TOKENS)),
                timeout_s=max(2.0, float(data.get("timeout_s") or DEFAULT_TIMEOUT_S)),
                tiered_thinking=bool(data.get("tiered_thinking", True)),
                is_default=make_default,
                updated_at=_utc_now(),
            )
            updated = [
                LlmProviderEntry(
                    **{**asdict(item), "is_default": False if make_default else item.is_default},
                )
                for item in self._entries
                if item.id != pid
            ]
            updated.append(entry)
            self._entries = updated
            self._save_unlocked()
            return entry

    def set_default(self, provider_id: str) -> LlmProviderEntry:
        key = provider_id.strip()
        with self._lock:
            target = next((e for e in self._entries if e.id == key), None)
            if target is None:
                raise KeyError(provider_id)
            self._entries = [
                LlmProviderEntry(**{**asdict(e), "is_default": e.id == key, "updated_at": _utc_now()})
                if e.id == key or e.is_default
                else e
                for e in self._entries
            ]
            self._save_unlocked()
            return next(e for e in self._entries if e.id == key)

    def delete(self, provider_id: str) -> bool:
        key = provider_id.strip()
        with self._lock:
            remaining = [e for e in self._entries if e.id != key]
            if len(remaining) == len(self._entries):
                return False
            if remaining and not any(e.is_default for e in remaining):
                first = remaining[0]
                remaining[0] = LlmProviderEntry(**{**asdict(first), "is_default": True})
            self._entries = remaining
            self._save_unlocked()
            return True

    def build_model(self, provider_id: str | None = None) -> tuple[OpenAICompatibleModel | None, str]:
        entry = self.get(provider_id) if provider_id else self.get_default()
        if entry is None:
            return None, ""
        model = OpenAICompatibleModel(
            base_url=entry.base_url,
            api_key=entry.api_key,
            model=entry.model,
            timeout_s=entry.timeout_s,
            max_tokens=entry.max_tokens,
            tiered_thinking=entry.tiered_thinking,
        )
        return model, entry.model

    def test_provider(self, provider_id: str) -> dict[str, Any]:
        entry = self.get(provider_id)
        if entry is None:
            raise KeyError(provider_id)
        model, _ = self.build_model(provider_id)
        if model is None:
            raise RuntimeError("模型初始化失败")
        t0 = time.monotonic()
        try:
            reply = model.complete(
                system="Respond with 'ok' only.",
                prompt="ping",
                temperature=0.0,
                thinking="disabled",
            )
            latency_ms = int((time.monotonic() - t0) * 1000)
            return {
                "ok": True,
                "provider_id": entry.id,
                "model": entry.model,
                "latency_ms": latency_ms,
                "reply_excerpt": (reply.text or "").strip()[:120],
                "error": "",
            }
        except (ModelUnavailable, ValueError, RuntimeError) as exc:
            latency_ms = int((time.monotonic() - t0) * 1000)
            return {
                "ok": False,
                "provider_id": entry.id,
                "model": entry.model,
                "latency_ms": latency_ms,
                "reply_excerpt": "",
                "error": _redact(str(exc) or exc.__class__.__name__, entry.api_key),
            }
