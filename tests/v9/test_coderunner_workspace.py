"""CodeRunner 工作区入向供给：会话文件 → 一次性沙箱副本。"""

from __future__ import annotations

import json
from pathlib import Path

from jagent.pes.harness.artifacts import ArtifactStore
from jagent.pes.model import ScriptedModel
from jagent.pes.subagents.coderunner import (
    CodeRunner,
    CodeRunStatus,
    CodeRunTask,
    build_coderunner_bundle,
)
from jagent.pes.subagents.coderunner.workspace import collect_workspace_files


def test_collect_workspace_files_filters_and_bounds(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    (ws / "sub").mkdir(parents=True)
    (ws / ".git").mkdir()
    (ws / "__pycache__").mkdir()
    (ws / "inputs").mkdir()
    (ws / "ok.txt").write_bytes(b"ok")
    (ws / "z.txt").write_bytes(b"zz")
    (ws / "sub" / "data.json").write_bytes(b"{}")
    (ws / "big.txt").write_bytes(b"12345")
    (ws / ".env").write_text("SECRET=1", encoding="utf-8")
    (ws / ".git" / "config").write_text("secret", encoding="utf-8")
    (ws / "__pycache__" / "junk.pyc").write_bytes(b"junk")
    (ws / "inputs" / "reserved.txt").write_text("reserved", encoding="utf-8")

    files = collect_workspace_files(ws, max_files=10, max_file_bytes=4, max_total_bytes=2)

    assert list(files) == ["ok.txt"]
    assert files["ok.txt"] == b"ok"


def test_coderunner_reads_existing_workspace_file(tmp_path: Path) -> None:
    """上游落盘的普通文件无需再次搬进 inputs，沙箱应能直接读到副本。"""
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "numbers.txt").write_text("2,3,5", encoding="utf-8")
    artifacts = ArtifactStore(tmp_path / "artifacts")
    action = {
        "action": "run",
        "script_path": "sum.py",
        "code": (
            "import json\n"
            "from pathlib import Path\n"
            "total = sum(int(x) for x in Path('numbers.txt').read_text(encoding='utf-8').split(','))\n"
            "Path('outputs').mkdir(exist_ok=True)\n"
            "Path('outputs/result.json').write_text(json.dumps({'sum': total}), encoding='utf-8')\n"
        ),
        "final": True,
        "answer": "sum=10",
    }
    model = ScriptedModel([action])
    bundle = build_coderunner_bundle(model, artifacts)

    res = bundle.fn({"goal": "读取当前工作区 numbers.txt 求和"}, ws, 30.0)

    assert res.ok is True, res
    assert res.data["data"] == {"sum": 10}
    assert (ws / "numbers.txt").read_text(encoding="utf-8") == "2,3,5"


def test_coderunner_seeded_copy_is_advertised_and_isolated(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "note.txt").write_text("host", encoding="utf-8")
    artifacts = ArtifactStore(tmp_path / "artifacts")
    action = {
        "action": "run",
        "script_path": "mutate.py",
        "code": (
            "from pathlib import Path\n"
            "assert Path('note.txt').read_text(encoding='utf-8') == 'host'\n"
            "Path('note.txt').write_text('sandbox', encoding='utf-8')\n"
            "Path('outputs').mkdir(exist_ok=True)\n"
            "Path('outputs/result.json').write_text('{\"ok\": true}', encoding='utf-8')\n"
        ),
        "final": True,
        "answer": "mutated sandbox copy",
    }
    model = ScriptedModel([action])
    bundle = build_coderunner_bundle(model, artifacts)

    res = bundle.fn({"goal": "验证工作区文件可见且写入隔离"}, ws, 30.0)

    assert res.ok is True, res
    assert "note.txt" in model.calls[0][1]
    assert (ws / "note.txt").read_text(encoding="utf-8") == "host"


def test_coderunner_refuses_seed_into_reserved_inputs(tmp_path: Path) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    model = ScriptedModel([])
    result = CodeRunner(model, artifacts).run(
        CodeRunTask(goal="拒绝覆盖 inputs"),
        seed_files={"inputs/inputs.json": json.dumps({"spoof": True}).encode()},
    )

    assert result.status is CodeRunStatus.ERROR
    assert result.unresolved and "seed" in result.unresolved[0]
    assert not model.calls
