# docs 索引

三类东西：**待办清单**（唯一）、**PES 设计与审查**（规格依据）、**Agent Roadmap**（外部教材）。

## 一、待办（唯一来源）

| 文件 | 内容 |
|---|---|
| `jagent-open-work.md` | 所有未完成 / 半成品 / 待接线 / 可选扩展 / 历史包袱，按批次排序。**要做事只看这一份。** |

## 二、PES 设计与审查（权威顺序）

冲突时按此顺序判定，不要用旧文档覆盖新事实：

```text
根目录 README.md（产品与架构总览）
  > jagent-pes-v2-architecture.md（实施规格）
    > jagent-pes-technical-architecture.md（更细的设计依据）
      > jagent-pes-redteam.md（为什么这么改：外部证据与被推翻的假设）
        > jagent-pes-conformance-audit.md（代码与实跑日志对文档的符合性）
```

| 文件 | 状态 |
|---|---|
| `jagent-pes-v2-architecture.md` | **权威**：扩展口、能力矩阵、CommitmentPolicy、事件扩展、I1–I11、验收链路 |
| `jagent-pes-technical-architecture.md` | 权威（细节；与上一条冲突以实施规格为准） |
| `jagent-pes-redteam.md` | 依据：12 条攻击、外部实证、被推翻的三条假设 |
| `jagent-pes-conformance-audit.md` | 审查记录：决策/不变量符合性、真实事件流、偏差清单 |

## 三、历史分析

| 文件 | 内容 |
|---|---|
| `jagent-history-archaeology.md` | 6 个月 git 量化分析：六次绕圈、有意为之 vs 历史遗留、可安全移除清单、"如果重来"的最短路径 |

## 四、Agent Roadmap（教材，只读）

`Agent Roadmap/` 是 18 篇关于 Agent Harness 的系列文章。**不是本项目规格**：与代码冲突时以代码和 PES 文档为准。保留它是因为 PES 的很多取舍（控制面薄、执行面厚、三阶段、可回放）能在里面找到出处。

## 五、不在本目录

- 运行日志与事件库：`data/pes/`（gitignored）；
- 一次性排查脚本：不入库；
- V8/V9 历史文档：已删除（用 `018a4ee` 之前的提交查看）。
