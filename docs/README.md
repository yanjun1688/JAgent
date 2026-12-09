# docs 索引

本目录有两类东西：**PES 设计与审查文档**（本项目的规格依据）和 **Agent Roadmap**
（外部教材，只读参考，不是本项目规格）。

## 一、PES 文档（权威顺序）

冲突时按这个顺序判定，**不要**用旧文档覆盖新事实：

```text
根目录 README.md（产品与架构总览）
  > jagent-pes-v2-architecture.md（实施规格）
    > jagent-pes-technical-architecture.md（更细的设计与决策依据）
      > jagent-pes-redteam.md（为什么这么改：外部证据与被推翻的假设）
        > jagent-pes-conformance-audit.md（代码与实跑日志对文档的符合性）
          > jagent-pes-mvp.md（最早一版分析，已被取代，仅留档）
```

| 文件 | 内容 | 状态 |
|---|---|---|
| `jagent-pes-v2-architecture.md` | 实施规格：扩展口、能力矩阵、CommitmentPolicy、事件扩展、I1–I11、验收链路 | **权威** |
| `jagent-pes-technical-architecture.md` | 完整技术架构：模块设计、流程时序、数据架构、接口、非功能 | 权威（细节；与上一条冲突以实施规格为准） |
| `jagent-pes-redteam.md` | 红队评审：12 条攻击、外部实证、被推翻的三条假设 | 依据 |
| `jagent-pes-conformance-audit.md` | 一致性审查：决策/不变量符合性、真实事件流、偏差清单 | 审查记录 |
| `jagent-pes-mvp.md` | 最早一版的复用分析（当时把 PES 理解成进化搜索，结论已作废） | 已取代，仅留档 |

## 一·补、架构考古（历史分析）

- `jagent-history-archaeology.md`：6 个月 git 历史的量化分析——六次绕圈、哪些是有意为之、哪些是历史遗留、可安全移除清单（A 级 / B 级 / 不建议动）、以及"如果重来"的最短路径。

## 一·补二、功能清单与上线 TODO

- `jagent-feature-inventory.md`：**按代码**核对的"后端已支持什么"「5 处半成品（H1–H5）」「6 处未验收（V1–V6）」「前端已接线/只有文案/无入口」，以及按优先级排的接线 TODO（P0 收口 → P1 前端 → P2 清理 → P3 新功能）。

## 一·补三、小而可发展（改动 ≤ 一次提交）

- `jagent-small-wins.md`：10 个"地基已付过钱、只差接线"的功能（S1–S10），含改动量、已存在的部分、能打通什么、验证方式，以及明确不该做的事。

## 二、Agent Roadmap（教材，只读）

`Agent Roadmap/` 是 18 篇关于 Agent Harness 的系列文章（从 Prompt 到 Harness、
控制面/执行面、错误分级、护栏、可观测、评测、薄厚之争等）。

- **它不是本项目规格**：与代码冲突时以代码和 PES 文档为准；
- 保留它的原因：PES 的很多设计取舍（控制面薄、执行面厚、三阶段、可回放）能在里面找到出处；
- `Agent Roadmap/README.md` 是这套文章的导读。

## 三、不在本目录的东西

- 运行日志与事件库：`data/pes/`（gitignored）；
- 一次性排查脚本：不入库；
- V8/V9 的历史文档：已删除（需要时用 git 历史里的 `018a4ee^` 之前的提交查看）。
