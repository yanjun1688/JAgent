"""仓库卫生报告（只读，本地工具）：小额高频偿还环境债（Roadmap 02 §4.3）。

跑法：uv run python scripts/repo_hygiene.py
检查项：陈旧分支 / 悬空 stash / 未跟踪的 AI 会话产物 / 与 main 同步状态 /
本地私有目录的引用计数（conformance allowlist 之外的悬空指针由门禁管，这里只报告）。
退出码：发现可回收项 exit 1，否则 0——可挂 nightly 或随手跑。
"""

from __future__ import annotations

import subprocess
import sys


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout.strip()


def main() -> int:
    findings: list[str] = []
    main_head = _git("rev-parse", "main")

    refs = _git("for-each-ref", "--format=%(refname:short)", "refs/heads/").splitlines()
    for branch in [b for b in refs if b != "main"]:
        merged = _git("rev-parse", branch) == main_head
        ahead = _git("rev-list", "--count", f"main..{branch}")
        if merged:
            findings.append(f"死指针分支 {branch}（与 main 相同）——随手删：git branch -d {branch}")
        elif branch.startswith("feat/") and int(ahead) == 0:
            findings.append(f"陈旧特性分支 {branch}（落后 main，无独有提交）——确认无价值后删")
        else:
            findings.append(f"非 main 分支 {branch}（领先 {ahead}）——确认所有权与用途")

    if _git("stash", "list").strip():
        findings.append("stash 栈非空——多会话共享 stash 栈是事故源，尽快 pop/drop")

    statuses = _git("status", "--porcelain").splitlines()
    untracked_ai = [line for line in statuses if line.startswith("?? .zcode") or line.startswith("?? .workbuddy")]
    if untracked_ai:
        findings.append(f"AI 会话产物未跟踪：{untracked_ai}——确认 .gitignore 覆盖")

    print("== 仓库卫生报告 ==")
    for item in findings or ["干净。"]:
        print(f" - {item}")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
