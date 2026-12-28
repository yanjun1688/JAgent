"""程序性记忆：可复用技能 SOP（Skills）。

按 `owner_user_id`（`"system"` 内置 / `user_id` 私有）隔离。
命中触发词时按需注入 Planner 围栏，并将推荐能力提权进候选清单。
"""

from __future__ import annotations

import json
import shutil
import threading
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jagent.pes.skill_packages import (
    MAX_SKILL_FILE_BYTES,
    collect_local_skill_package,
    extract_explicit_skill,
    fetch_skill_markdown_from_url,
    parse_skill_markdown,
    sanitize_skill_id,
    scan_skill_risks,
    stage_skill_scripts_to_workspace,
    validate_script_map,
    write_skill_package_dir,
)

MAX_SKILL_NAME = 60
MAX_SKILL_DESC = 200
MAX_SKILL_INSTRUCTIONS = 1200


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _norm_user(user_id: str | None) -> str:
    cleaned = (user_id or "").strip()
    return cleaned or "default"


def _str_tuple(raw: Any, *, max_len: int = 40, limit: int = 12) -> tuple[str, ...]:
    if not isinstance(raw, (list, tuple)):
        return ()
    out: list[str] = []
    for item in raw:
        val = str(item).strip()[:max_len]
        if val and val not in out:
            out.append(val)
        if len(out) >= limit:
            break
    return tuple(out)


@dataclass(frozen=True)
class SkillItem:
    id: str
    owner_user_id: str
    name: str
    description: str
    triggers: tuple[str, ...]
    instructions: str
    recommended_capabilities: tuple[str, ...] = ()
    prompt_template: str = ""
    enabled: bool = True
    builtin: bool = False
    updated_at: str = ""
    version: str = "1.0.0"
    source_type: str = "manual"
    source_ref: str = ""
    scripts: tuple[str, ...] = ()
    risk_warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "owner_user_id": self.owner_user_id,
            "name": self.name,
            "description": self.description,
            "triggers": list(self.triggers),
            "instructions": self.instructions,
            "recommended_capabilities": list(self.recommended_capabilities),
            "prompt_template": self.prompt_template,
            "enabled": self.enabled,
            "builtin": self.builtin,
            "updated_at": self.updated_at,
            "version": self.version,
            "source_type": self.source_type,
            "source_ref": self.source_ref,
            "scripts": list(self.scripts),
            "risk_warnings": list(self.risk_warnings),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SkillItem:
        return cls(
            id=str(data.get("id") or f"skill_{uuid.uuid4().hex[:8]}"),
            owner_user_id=_norm_user(str(data.get("owner_user_id") or "")),
            name=str(data.get("name") or "").strip()[:MAX_SKILL_NAME],
            description=str(data.get("description") or "").strip()[:MAX_SKILL_DESC],
            triggers=_str_tuple(data.get("triggers")),
            instructions=str(data.get("instructions") or "").strip()[:MAX_SKILL_INSTRUCTIONS],
            recommended_capabilities=_str_tuple(data.get("recommended_capabilities"), max_len=64),
            prompt_template=str(data.get("prompt_template") or "").strip()[:MAX_SKILL_INSTRUCTIONS],
            enabled=bool(data.get("enabled", True)),
            builtin=bool(data.get("builtin", False)),
            updated_at=str(data.get("updated_at") or _utc_now()),
            version=str(data.get("version") or "1.0.0"),
            source_type=str(data.get("source_type") or ("builtin" if data.get("builtin") else "manual")),
            source_ref=str(data.get("source_ref") or ""),
            scripts=_str_tuple(data.get("scripts"), max_len=120, limit=20),
            risk_warnings=_str_tuple(data.get("risk_warnings"), max_len=240, limit=30),
        )


BUILTIN_SKILLS: tuple[SkillItem, ...] = (
    SkillItem(
        id="builtin_apifox_pytest",
        owner_user_id="system",
        name="Apifox 接口自动化测试",
        description="导出 Apifox 目录接口，生成并执行 pytest 回归用例，输出覆盖与失败摘要。",
        triggers=("apifox", "接口测试", "pytest", "导出接口"),
        instructions=(
            "1. 先调用 apifox_export_folder（传入 project_id 与 folder_id）导出目标目录及子目录全部接口定义；\n"
            "2. 使用 code_runner 依据导出的接口路径、请求参数与响应结构编写独立的 pytest 测试文件；\n"
            "3. 调用 test_run_pytest 执行测试并采集通过/失败明细；\n"
            "4. 若用户要求落盘报告，用 fs_write 写入 Markdown 测试报告，最后如实汇报通过率与失败原因。"
        ),
        recommended_capabilities=("apifox_export_folder", "code_runner", "test_run_pytest", "fs_write", "fs_read"),
        prompt_template=(
            "请帮我对 Apifox 项目 <填项目ID> 的目录 <填目录ID> 做一次接口自动化测试：\n"
            "1. 导出该目录及子目录下的接口定义；\n"
            "2. 用 code_runner 生成 pytest 测试脚本并执行；\n"
            "3. 输出测试报告并告诉我通过率与失败接口明细。"
        ),
        enabled=True,
        builtin=True,
        updated_at="2026-12-26T00:00:00Z",
    ),
    SkillItem(
        id="builtin_stock_compare",
        owner_user_id="system",
        name="A 股行情对比快报",
        description="核验两只股票代码与交易日，拉取区间日线并用 Python 计算涨跌幅与极值，写入对比报告。",
        triggers=("对比", "行情", "股票", "涨跌幅", "财报", "快报"),
        instructions=(
            "1. 先查清目标股票准确代码与近 N 个交易日区间，拉取各自日线行情或财报数据；\n"
            "2. 使用 code_runner 编写 Python 脚本精确计算区间涨跌幅、最高价、最低价和日均成交额（严禁手算）；\n"
            "3. 用 fs_write 将完整对比分析写入 Markdown 报告文件，并用 fs_read 核验后向用户汇报核心结论。"
        ),
        recommended_capabilities=("explore", "code_runner", "fs_write", "fs_read"),
        prompt_template=(
            "帮我对比「贵州茅台」和「宁德时代」最近 20 个交易日的行情表现：\n"
            "1. 查清两只股票代码并拉取近 20 个交易日日线行情；\n"
            "2. 用 code_runner 计算区间涨跌幅、最高/最低价和日均成交额；\n"
            "3. 将完整对比报告写入 a_share_compare.md，核验后向我汇报核心结论。"
        ),
        enabled=True,
        builtin=True,
        updated_at="2026-12-26T00:00:00Z",
    ),
)

_BUILTIN_BY_ID: dict[str, SkillItem] = {s.id: s for s in BUILTIN_SKILLS}


class SkillStore:
    """线程安全的本地 JSON 技能存储（内置只读可开关 + 按用户隔离自定义技能）。"""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    def _read_unlocked(self) -> dict[str, Any]:
        if not self.path.is_file():
            return {"disabled_builtins": {}, "custom": []}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"disabled_builtins": {}, "custom": []}
        if not isinstance(raw, dict):
            return {"disabled_builtins": {}, "custom": []}
        return {
            "disabled_builtins": dict(raw.get("disabled_builtins") or {}),
            "custom": [dict(i) for i in (raw.get("custom") or ()) if isinstance(i, dict)],
        }

    def _write_unlocked(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def list_skills(self, user_id: str = "default", *, enabled_only: bool = False) -> list[SkillItem]:
        uid = _norm_user(user_id)
        with self._lock:
            data = self._read_unlocked()
        disabled = set(data["disabled_builtins"].get(uid) or ())
        out: list[SkillItem] = []
        for b in BUILTIN_SKILLS:
            is_enabled = b.id not in disabled
            if enabled_only and not is_enabled:
                continue
            out.append(
                SkillItem(
                    id=b.id,
                    owner_user_id=b.owner_user_id,
                    name=b.name,
                    description=b.description,
                    triggers=b.triggers,
                    instructions=b.instructions,
                    recommended_capabilities=b.recommended_capabilities,
                    prompt_template=b.prompt_template,
                    enabled=is_enabled,
                    builtin=True,
                    updated_at=b.updated_at,
                )
            )
        custom_items = [SkillItem.from_dict(raw) for raw in data["custom"]]
        for item in sorted(custom_items, key=lambda s: s.updated_at, reverse=True):
            if item.owner_user_id != uid:
                continue
            if enabled_only and not item.enabled:
                continue
            out.append(item)
        return out

    def create(
        self,
        *,
        name: str,
        description: str,
        triggers: Sequence[str],
        instructions: str,
        recommended_capabilities: Sequence[str] = (),
        prompt_template: str = "",
        user_id: str = "default",
    ) -> SkillItem:
        clean_name = (name or "").strip()[:MAX_SKILL_NAME]
        clean_inst = (instructions or "").strip()[:MAX_SKILL_INSTRUCTIONS]
        if not clean_name or not clean_inst:
            raise ValueError("skill name and instructions are required")
        item = SkillItem(
            id=f"skill_{uuid.uuid4().hex[:8]}",
            owner_user_id=_norm_user(user_id),
            name=clean_name,
            description=(description or clean_name).strip()[:MAX_SKILL_DESC],
            triggers=_str_tuple(list(triggers)),
            instructions=clean_inst,
            recommended_capabilities=_str_tuple(list(recommended_capabilities), max_len=64),
            prompt_template=(prompt_template or "").strip()[:MAX_SKILL_INSTRUCTIONS],
            enabled=True,
            builtin=False,
            updated_at=_utc_now(),
        )
        with self._lock:
            data = self._read_unlocked()
            data["custom"].append(item.to_dict())
            self._write_unlocked(data)
        return item

    def update(
        self,
        skill_id: str,
        *,
        user_id: str = "default",
        enabled: bool | None = None,
        name: str | None = None,
        description: str | None = None,
        triggers: Sequence[str] | None = None,
        instructions: str | None = None,
        recommended_capabilities: Sequence[str] | None = None,
        prompt_template: str | None = None,
    ) -> SkillItem:
        uid = _norm_user(user_id)
        if skill_id in _BUILTIN_BY_ID:
            base = _BUILTIN_BY_ID[skill_id]
            with self._lock:
                data = self._read_unlocked()
                cur_disabled = list(data["disabled_builtins"].get(uid) or ())
                if enabled is True and skill_id in cur_disabled:
                    cur_disabled.remove(skill_id)
                elif enabled is False and skill_id not in cur_disabled:
                    cur_disabled.append(skill_id)
                data["disabled_builtins"][uid] = cur_disabled
                self._write_unlocked(data)
            is_en = skill_id not in cur_disabled
            return replace(base, enabled=is_en)

        with self._lock:
            data = self._read_unlocked()
            for idx, raw in enumerate(data["custom"]):
                cur = SkillItem.from_dict(raw)
                if cur.id != skill_id or cur.owner_user_id != uid:
                    continue
                nxt = SkillItem(
                    id=cur.id,
                    owner_user_id=cur.owner_user_id,
                    name=cur.name if name is None else (name.strip()[:MAX_SKILL_NAME] or cur.name),
                    description=(cur.description if description is None else description.strip()[:MAX_SKILL_DESC]),
                    triggers=cur.triggers if triggers is None else _str_tuple(list(triggers)),
                    instructions=(
                        cur.instructions
                        if instructions is None
                        else (instructions.strip()[:MAX_SKILL_INSTRUCTIONS] or cur.instructions)
                    ),
                    recommended_capabilities=(
                        cur.recommended_capabilities
                        if recommended_capabilities is None
                        else _str_tuple(list(recommended_capabilities), max_len=64)
                    ),
                    prompt_template=(
                        cur.prompt_template
                        if prompt_template is None
                        else prompt_template.strip()[:MAX_SKILL_INSTRUCTIONS]
                    ),
                    enabled=cur.enabled if enabled is None else bool(enabled),
                    builtin=False,
                    version=cur.version,
                    source_type=cur.source_type,
                    source_ref=cur.source_ref,
                    scripts=cur.scripts,
                    risk_warnings=cur.risk_warnings,
                    updated_at=_utc_now(),
                )
                data["custom"][idx] = nxt.to_dict()
                self._write_unlocked(data)
                return nxt
        raise KeyError(skill_id)

    def delete(self, skill_id: str, *, user_id: str = "default") -> bool:
        if skill_id in _BUILTIN_BY_ID:
            raise ValueError("builtin skill cannot be deleted")
        uid = _norm_user(user_id)
        with self._lock:
            data = self._read_unlocked()
            before = len(data["custom"])
            data["custom"] = [
                raw
                for raw in data["custom"]
                if not (str(raw.get("id") or "") == skill_id and _norm_user(str(raw.get("owner_user_id") or "")) == uid)
            ]
            if len(data["custom"]) == before:
                return False
            self._write_unlocked(data)
            pkg = self._package_dir_if_exists(skill_id)
            if pkg is not None:
                shutil.rmtree(pkg, ignore_errors=True)
            return True

    @property
    def packages_dir(self) -> Path:
        return self.path.parent / "skills"

    def _package_dir(self, skill_id: str) -> Path:
        safe = sanitize_skill_id(skill_id)
        base = self.packages_dir.resolve()
        target = (base / safe).resolve()
        if not target.is_relative_to(base):
            raise ValueError(f"非法技能包路径: {skill_id!r}")
        return target

    def _package_dir_if_exists(self, skill_id: str) -> Path | None:
        target = self._package_dir(skill_id)
        return target if target.is_dir() else None

    def get(self, skill_id: str, *, user_id: str = "default") -> SkillItem | None:
        for item in self.list_skills(user_id=user_id, enabled_only=False):
            if item.id == skill_id:
                return item
        return None

    def import_from_markdown(
        self,
        raw_md: str,
        *,
        user_id: str = "default",
        source_type: str = "markdown",
        source_ref: str = "",
        scripts: dict[str, str] | None = None,
    ) -> SkillItem:
        """解析 SKILL.md 并持久化为独立技能包目录。"""
        parsed = parse_skill_markdown(raw_md)
        clean_scripts = validate_script_map(scripts)
        risk_warnings = scan_skill_risks(raw_md, clean_scripts)
        uid = _norm_user(user_id)
        slug = sanitize_skill_id(parsed["name"])
        skill_id = f"sk_{slug}_{uuid.uuid4().hex[:6]}"
        item = SkillItem(
            id=skill_id,
            owner_user_id=uid,
            name=parsed["name"][:MAX_SKILL_NAME],
            description=parsed["description"][:MAX_SKILL_DESC],
            triggers=parsed["triggers"],
            instructions=parsed["instructions"][:MAX_SKILL_INSTRUCTIONS],
            recommended_capabilities=parsed["recommended_capabilities"],
            prompt_template=parsed["prompt_template"][:MAX_SKILL_INSTRUCTIONS],
            enabled=True,
            builtin=False,
            updated_at=_utc_now(),
            version=parsed["version"],
            source_type=source_type,
            source_ref=source_ref[:500],
            scripts=tuple(sorted(clean_scripts.keys())),
            risk_warnings=risk_warnings,
        )
        pkg_dir = self._package_dir(skill_id)
        write_skill_package_dir(pkg_dir, raw_md, clean_scripts)
        with self._lock:
            data = self._read_unlocked()
            data["custom"].append(item.to_dict())
            self._write_unlocked(data)
        return item

    def import_from_local_path(self, dir_path: str | Path, *, user_id: str = "default") -> SkillItem:
        """从本地目录导入 SKILL.md + scripts/。"""
        raw_md, scripts, resolved_ref = collect_local_skill_package(dir_path)
        return self.import_from_markdown(
            raw_md,
            user_id=user_id,
            source_type="local",
            source_ref=resolved_ref,
            scripts=scripts,
        )

    def import_from_url(self, url: str, *, user_id: str = "default") -> SkillItem:
        """从 http(s) URL 导入单个 SKILL.md。"""
        raw_md = fetch_skill_markdown_from_url(url)
        return self.import_from_markdown(
            raw_md,
            user_id=user_id,
            source_type="url",
            source_ref=url.strip(),
        )

    def read_files(self, skill_id: str, *, user_id: str = "default") -> dict[str, Any]:
        """读取技能包中的 SKILL.md 与 scripts/* 源码用于人工审计。"""
        item = self.get(skill_id, user_id=user_id)
        if item is None:
            raise KeyError(skill_id)
        pkg_dir = self._package_dir_if_exists(skill_id)
        files: list[dict[str, str]] = []
        if pkg_dir is not None and (pkg_dir / "SKILL.md").is_file():
            pkg_root = pkg_dir.resolve()
            for fp in sorted(pkg_dir.rglob("*")):
                if fp.is_symlink() or not fp.is_file():
                    continue
                resolved = fp.resolve()
                if not resolved.is_relative_to(pkg_root):
                    continue
                if resolved.stat().st_size > MAX_SKILL_FILE_BYTES:
                    continue
                rel = resolved.relative_to(pkg_root).as_posix()
                files.append({"path": rel, "content": resolved.read_text(encoding="utf-8", errors="replace")})
        else:
            caps = ", ".join(item.recommended_capabilities)
            trigs = ", ".join(item.triggers)
            synthesized = (
                f"---\nname: {item.name}\ndescription: {item.description}\n"
                f"version: {item.version}\n"
                + (f"triggers: [{trigs}]\n" if trigs else "")
                + (f"allowed-tools: [{caps}]\n" if caps else "")
                + f"---\n\n{item.instructions}\n"
            )
            files.append({"path": "SKILL.md", "content": synthesized})
        return {
            "id": item.id,
            "name": item.name,
            "version": item.version,
            "source_type": item.source_type,
            "source_ref": item.source_ref,
            "risk_warnings": list(item.risk_warnings),
            "files": files,
        }

    def stage_scripts(self, skill_ids: tuple[str, ...], workspace: Path) -> list[str]:
        """将命中技能的 scripts/ 只读复制到任务隔离工作区。"""
        staged: list[str] = []
        for skill_id in skill_ids:
            pkg_dir = self._package_dir_if_exists(skill_id)
            if pkg_dir is None:
                continue
            staged.extend(stage_skill_scripts_to_workspace(pkg_dir, sanitize_skill_id(skill_id), workspace))
        return staged

    def match_detailed(
        self,
        user_id: str = "default",
        query: str = "",
        *,
        limit: int = 2,
        max_chars: int = 2000,
    ) -> tuple[str, tuple[str, ...], tuple[str, ...]]:
        """匹配已启用技能（含 `/skill-name` 显式激活），返回 `(SOP 围栏, 推荐能力, 命中技能 ID)`。"""
        q = (query or "").strip().lower()
        if not q:
            return "", (), ()
        explicit_slug = extract_explicit_skill(query)
        scored: list[tuple[int, SkillItem]] = []
        for skill in self.list_skills(user_id=user_id, enabled_only=True):
            hits = sum(1 for kw in skill.triggers if kw.lower() in q)
            if skill.name.lower() in q:
                hits += 2
            if explicit_slug and explicit_slug in {sanitize_skill_id(skill.name), sanitize_skill_id(skill.id)}:
                hits += 100
            if hits > 0:
                scored.append((hits, skill))
        if not scored:
            return "", (), ()
        scored.sort(key=lambda pair: (pair[0], pair[1].updated_at), reverse=True)
        chosen = [pair[1] for pair in scored[: max(1, limit)]]

        blocks: list[str] = []
        used = 0
        caps: list[str] = []
        matched_ids: list[str] = []
        for skill in chosen:
            extra = ""
            if skill.scripts:
                staged_dir = f"skill_scripts/{sanitize_skill_id(skill.id)}/scripts"
                scripts_list = ", ".join(skill.scripts)
                extra = f"\n附带脚本（已只读投放到工作区 `{staged_dir}/`，如需执行请通过 code_runner）：{scripts_list}"
            block = f"### 技能：{skill.name} (v{skill.version})\n{skill.instructions}{extra}"
            if used + len(block) + 2 > max_chars:
                break
            blocks.append(block)
            used += len(block) + 2
            matched_ids.append(skill.id)
            for cap in skill.recommended_capabilities:
                if cap not in caps:
                    caps.append(cap)
        return "\n\n".join(blocks), tuple(caps), tuple(matched_ids)

    def match_for_query(
        self,
        user_id: str = "default",
        query: str = "",
        *,
        limit: int = 2,
        max_chars: int = 2000,
    ) -> tuple[str, tuple[str, ...]]:
        """按触发词匹配当前用户已启用的技能，返回 `(SOP 围栏文本, 推荐能力元组)`。"""
        sop, caps, _matched_ids = self.match_detailed(
            user_id=user_id,
            query=query,
            limit=limit,
            max_chars=max_chars,
        )
        return sop, caps
