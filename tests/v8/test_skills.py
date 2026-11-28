"""用户可安装 Agent Skill（D-084）：数据面行为。

Given/When/Then：
- Given 数据根下有 SKILL.md 文件夹，When 扫描，Then 按目录名产出有效清单与
  invalid 明细（BOM/CRLF/缺闭合/非UTF-8/巨文件全不抛穿）；
- Given 生态 CLI，When 安装，Then 走 staging + argv 归置、重名拒绝；
- Given run 指纹，When 采样，Then 只由有效 SKILL.md 字节决定。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from jagent.skills import (
    SkillError,
    SkillInfo,
    discover_skills,
    install_skill,
    manifest_hash,
    remove_skill,
)

_DESCRIPTION = "Helps users discover and install agent skills from the ecosystem."


def _make_skill(root: Path, name: str, text: str) -> Path:
    folder = root / name
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(text, encoding="utf-8")
    return folder


def _skill_text(description: str = _DESCRIPTION) -> str:
    return f"---\nname: whatever\ndescription: {description}\n---\n\n# body\n"


@pytest.fixture()
def skills_root(tmp_path: Path) -> Path:
    return tmp_path / "skills"


# --------------------------------------------------------------------------- #
# 发现
# --------------------------------------------------------------------------- #


def test_valid_skill_is_discovered_with_dir_name_as_canonical(skills_root: Path) -> None:
    """Given frontmatter name 与目录名不一致，When 扫描，Then 目录名是唯一权威。"""
    _make_skill(skills_root, "find-skills", _skill_text())
    scan = discover_skills(skills_root)
    assert scan.invalid == ()
    assert scan.valid == (
        SkillInfo(name="find-skills", description=_DESCRIPTION, path=skills_root / "find-skills" / "SKILL.md"),
    )


def test_bom_and_crlf_are_tolerated(skills_root: Path) -> None:
    """Given utf-8-sig BOM 与 CRLF 行尾（Windows 常态），When 扫描，Then 正常解析。"""
    folder = _make_skill(skills_root, "find-skills", _skill_text())
    raw = (folder / "SKILL.md").read_bytes().decode("utf-8").replace("\n", "\r\n")
    (folder / "SKILL.md").write_bytes(b"\xef\xbb\xbf" + raw.encode("utf-8"))
    scan = discover_skills(skills_root)
    assert [info.name for info in scan.valid] == ["find-skills"]


def test_multi_line_description_is_joined(skills_root: Path) -> None:
    _make_skill(
        skills_root,
        "find-skills",
        "---\nname: find-skills\ndescription: line one\n  continued line\n---\n",
    )
    scan = discover_skills(skills_root)
    assert scan.valid[0].description == "line one continued line"


def test_missing_description_is_invalid_not_fatal(skills_root: Path) -> None:
    """Given frontmatter 缺 description，When 扫描，Then 记入 invalid（带原因），
    不抛异常也不静默消失——安装坏 skill 不能让整个应用拒绝启动。"""
    _make_skill(skills_root, "bad-skill", "---\nname: bad-skill\n---\n")
    scan = discover_skills(skills_root)
    assert scan.valid == ()
    assert len(scan.invalid) == 1
    assert scan.invalid[0].name == "bad-skill"
    assert "description" in scan.invalid[0].reason


def test_unclosed_frontmatter_is_invalid(skills_root: Path) -> None:
    _make_skill(skills_root, "bad-skill", "---\nname: bad-skill\ndescription: x\n")
    scan = discover_skills(skills_root)
    assert scan.valid == () and len(scan.invalid) == 1


def test_non_utf8_skill_md_is_invalid(skills_root: Path) -> None:
    folder = _make_skill(skills_root, "bad-skill", "---\ndescription: x\n---\n")
    (folder / "SKILL.md").write_bytes(b"\xff\xfe\x00bad")
    scan = discover_skills(skills_root)
    assert scan.valid == () and len(scan.invalid) == 1


def test_invalid_dir_name_is_reported(skills_root: Path) -> None:
    _make_skill(skills_root, "Bad Name", _skill_text())
    scan = discover_skills(skills_root)
    assert scan.valid == () and scan.invalid[0].name == "Bad Name"


def test_stray_files_and_plain_dirs_are_ignored(skills_root: Path) -> None:
    skills_root.mkdir()
    (skills_root / "README.md").write_text("note", encoding="utf-8")
    (skills_root / "not-a-skill").mkdir()
    (skills_root / "nested" / "deep").mkdir(parents=True)
    _make_skill(skills_root, "find-skills", _skill_text())
    scan = discover_skills(skills_root)
    assert [info.name for info in scan.valid] == ["find-skills"]
    assert scan.invalid == ()


def test_missing_root_is_a_legal_zero_state(skills_root: Path) -> None:
    """Given 数据根还没有 skills 目录（全新部署），When 扫描，Then 空清单不报错。"""
    assert discover_skills(skills_root).valid == ()
    assert discover_skills(None).valid == ()
    assert discover_skills(None).invalid == ()


# --------------------------------------------------------------------------- #
# 指纹
# --------------------------------------------------------------------------- #


def test_manifest_hash_is_stable_and_content_bound(skills_root: Path) -> None:
    """Given 同一批 SKILL.md，When 两次采样，Then 相等；改一个字节则变。"""
    _make_skill(skills_root, "find-skills", _skill_text())
    first = manifest_hash(skills_root)
    assert manifest_hash(skills_root) == first
    _make_skill(skills_root, "a-second", _skill_text("another"))
    assert manifest_hash(skills_root) != first
    folder = skills_root / "find-skills"
    (folder / "SKILL.md").write_text(_skill_text("changed"), encoding="utf-8")
    assert manifest_hash(skills_root) != first


def test_manifest_hash_ignores_invalid_skills(skills_root: Path) -> None:
    """指纹描述的是「会影响规划的内容」：invalid skill 不参与（与注入口径一致）。"""
    _make_skill(skills_root, "find-skills", _skill_text())
    base = manifest_hash(skills_root)
    _make_skill(skills_root, "bad-skill", "not frontmatter")
    assert manifest_hash(skills_root) == base


# --------------------------------------------------------------------------- #
# 安装 / 移除（run_fn 打桩，不联网）
# --------------------------------------------------------------------------- #


def _stub_runner(record: list[tuple[list[str], Path]]):
    def run(argv: list[str], cwd: Path) -> None:
        record.append((argv, cwd))
        skill = argv[argv.index("--skill") + 1]
        folder = Path(cwd) / ".agents" / "skills" / skill
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(_skill_text(), encoding="utf-8")

    return run


def test_install_places_skill_via_staging(skills_root: Path) -> None:
    """Given CLI 在 staging 产出 .agents/skills/<name>，When 安装，Then 归置到
    skills 根且 argv 是固定形状；skills 根不被 CLI 直接污染（cwd 是临时目录）。"""
    record: list[tuple[list[str], Path]] = []
    info = install_skill(
        skills_root,
        "https://github.com/vercel-labs/skills",
        "find-skills",
        runner=_stub_runner(record),
    )
    assert info.name == "find-skills"
    assert (skills_root / "find-skills" / "SKILL.md").is_file()
    argv, cwd = record[0]
    assert argv == [
        "npx",
        "-y",
        "skills@latest",
        "add",
        "https://github.com/vercel-labs/skills",
        "--skill",
        "find-skills",
        "-y",
        "--copy",
    ]
    assert Path(cwd) != skills_root
    assert not (skills_root / "skills-lock.json").exists()


def test_install_refuses_duplicate_name(skills_root: Path) -> None:
    _make_skill(skills_root, "find-skills", _skill_text())
    record: list[tuple[list[str], Path]] = []
    with pytest.raises(SkillError, match="已存在"):
        install_skill(skills_root, "vercel-labs/skills", "find-skills", runner=_stub_runner(record))
    assert record == [], "拒绝时不得触碰外部 CLI"


def test_install_refuses_bad_names_and_empty_repo(skills_root: Path) -> None:
    with pytest.raises(SkillError):
        install_skill(skills_root, "vercel-labs/skills", "../escape", runner=_stub_runner([]))
    with pytest.raises(SkillError):
        install_skill(skills_root, "  ", "find-skills", runner=_stub_runner([]))


def test_install_cli_failure_propagates_and_leaves_nothing(skills_root: Path) -> None:
    """Given CLI 失败，When 安装，Then 错误透传且 skills 根无残留。"""

    def failing(argv: list[str], cwd: Path) -> None:
        raise SkillError("skills CLI 失败（exit 1）：network unreachable")

    with pytest.raises(SkillError, match="network unreachable"):
        install_skill(skills_root, "vercel-labs/skills", "find-skills", runner=failing)
    assert not (skills_root / "find-skills").exists()


def test_install_product_without_skill_md_is_rejected(skills_root: Path) -> None:
    """Given CLI 声称装了但产物缺 SKILL.md，When 安装，Then 拒绝归置。"""

    def hollow(argv: list[str], cwd: Path) -> None:
        (Path(cwd) / ".agents" / "skills" / "find-skills").mkdir(parents=True)

    with pytest.raises(SkillError, match="SKILL.md"):
        install_skill(skills_root, "vercel-labs/skills", "find-skills", runner=hollow)
    assert not (skills_root / "find-skills").exists()


def test_install_with_broken_product_is_invalid_not_silent(skills_root: Path) -> None:
    """Given 装上了但 frontmatter 缺 description，When 安装，Then 报校验失败，
    不把坏 skill 假装成成功。"""

    def bad(argv: list[str], cwd: Path) -> None:
        folder = Path(cwd) / ".agents" / "skills" / "find-skills"
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text("---\nname: find-skills\n---\n", encoding="utf-8")

    with pytest.raises(SkillError, match="description"):
        install_skill(skills_root, "vercel-labs/skills", "find-skills", runner=bad)


# --------------------------------------------------------------------------- #
# 移除
# --------------------------------------------------------------------------- #


def test_remove_deletes_the_skill_folder(skills_root: Path) -> None:
    _make_skill(skills_root, "find-skills", _skill_text())
    remove_skill(skills_root, "find-skills")
    assert not (skills_root / "find-skills").exists()


def test_remove_unknown_and_bad_names_fail(skills_root: Path) -> None:
    with pytest.raises(SkillError, match="不存在"):
        remove_skill(skills_root, "find-skills")
    with pytest.raises(SkillError, match="只允许"):
        remove_skill(skills_root, "..")
