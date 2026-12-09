# PES 文档索引

本目录只放 PES 相关的设计与审查文档。V8/V9 的历史文档已随 V8 一并移除
（需要时用 git 历史查看）。

## 权威顺序

冲突时按这个顺序判定，**不要**用旧文档覆盖新事实：

```text
README.md（产品与架构总览）
  > 01-architecture（实施规格）
    > 02-technical-architecture（更细的设计与决策依据）
      > 03-redteam（为什么这么改：外部证据与被推翻的假设）
        > 04-conformance-audit（代码与实跑日志对文档的符合性）
          > 99-legacy-mvp（最早一版分析，已被取代，仅留档）
```

## 文件

| 文件 | 内容 | 状态 |
|---|---|---|
| `jagent-pes-v2-architecture.md` | 实施规格：F1 扩展口、能力矩阵、CommitmentPolicy、事件扩展、I1–I11、两条验收链路 | **权威** |
| `jagent-pes-technical-architecture.md` | 更完整的技术架构：模块设计、流程时序、数据架构、接口、非功能 | 权威（细节；与 01 冲突时以 01 为准） |
| `jagent-pes-redteam.md` | 红队评审：12 条攻击、外部实证（arXiv / Nature / Anthropic）、被推翻的三条假设 | 依据 |
| `jagent-pes-conformance-audit.md` | 一致性审查：14 条决策 / 11 条不变量的符合性、真实事件流、12 处偏差 | 审查记录 |
| `jagent-pes-mvp.md` | 最早一版的复用分析（当时把 PES 理解成进化搜索，结论已作废） | 已取代，仅留档 |

## 不在这里的东西

- 运行日志与事件库：`data/pes/`（gitignored）；
- 一次性排查脚本：不放仓库；
- V8/V9 文档：已删除，git 历史可查（tag/commit 见仓库日志）。
