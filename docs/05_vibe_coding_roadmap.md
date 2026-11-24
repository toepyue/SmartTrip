# SmartTrip Vibe Coding 分阶段开发路线图

使用本清单一步步引导 Claude 完成开发。**强烈建议每次只做一个里程碑并跑通测试**，不要一次性让 Claude 生成整个前后端应用。

---

## 里程碑 1：后端骨架、计算 API 与模拟夹具（对应 Sprint 1）

**目标：** 搭建基础工程，实现可复现的预算/日程确定性校验以及东京 Demo 夹具，并通过契约单元测试。

* [ ] **1.1 初始化工程：** 初始化 `backend/`（FastAPI + SQLite + SQLAlchemy + pytest）和 `frontend/`（Vite + React + TS + Tailwind）。
* [ ] **1.2 受控时钟与 Fixtures：** 实现 `backend/app/adapters/`，内置 `tokyo.json`（含 `T-12`、`H-07`、`H-09`、`R-04`、`R-08`、`FX-01` 以及缺失证据/失败场景夹具）。所有适配器返回均附带 `source_id`、`observed_at`、`expires_at` 和 `mode="MOCK"`。
* [ ] **1.3 计算 API（F-01）：** 实现 `calculate_budget`（Decimal `ROUND_HALF_UP`、`UNKNOWN_FX`、`INVALID_INPUT`）、`check_schedule`（UTC + IANA 时区、重叠检查、默认 15 分钟缓冲、酒店夜数覆盖）和 `validate_itinerary`（总体状态映射 + `input_hash`）。
* [ ] **1.4 契约测试：** 编写 `test_calculation_contracts.py` 验证：
  * `AT-05` 金额：$1800 + 1800 + 300 + 600 + 300 = 4800$（余量 $200$）。
  * `AT-05` 时间：`09:40` 抵达 + `45m` 换乘 + `15m` 缓冲无法赶上 `10:00` 会议（判定 `fail`）。
  * 缺少汇率或路线耗时返回 `unknown`（`Needs attention`），绝不默认为 `0`。
  * 相同输入重复调用产出完全一致的哈希与结果。

> **可以直接发给 Claude 的 Prompt：**
> *“请先阅读 `CLAUDE.md` 和 `docs/04_architecture_and_api_contracts.md`。我们现在开始实现里程碑 1：搭建 FastAPI 后端和 SQLite 数据模型，创建东京演示 `MOCK` 夹具（`tokyo.json`），并实现确定性的 Calculation API（`calculate_budget`、`check_schedule`、`validate_itinerary`）及其完整的 pytest 契约测试。”*

---

## 里程碑 2：行程管理、确定性规划器与核心 UI（对应 Sprint 2）

**目标：** 在不依赖外部 LLM Key 的情况下，通过确定性演示规划器端到端跑通 `UC-01` 至 `UC-06`。

* [ ] **2.1 会话隔离与行程 CRUD（UC-01, UC-02, UC-11）：** 实现 `X-Session-Id` 归属权校验、自然语言目标解析为结构化字段、字段级报错（最多 7 天、结束日期不早于开始、预算为正）、日历夹具授权/撤销以及行程级联删除。
* [ ] **2.2 有界编排器与演示规划器（UC-03, UC-04, UC-12）：** 实现 `AgentOrchestrator`（强制最多 12 次调用、最多 2 次修复、90 秒超时、单行程 1 个活跃运行）以及 `DeterministicDemoPlanner`（组装候选方案、调用计算 API、必要时修复、支持 `Stop` 中止）。
* [ ] **2.3 前端界面 UI-01 与 UI-02：** 实现 `TripInputPage`（目标输入 + 结构化确认 + 显式隐私授权勾选）与 `ItineraryPage`（按日时间轴、`LOCKED` 会议徽章、预算明细、`MOCK` 证据抽屉、校验状态横幅）。
* [ ] **2.4 验收测试：** 编写并跑通 `AT-01`、`AT-02`、`AT-03`、`AT-04`、`AT-06`、`AT-11`、`AT-12`。

> **可以直接发给 Claude 的 Prompt：**
> *“现在我们推进 `docs/05_vibe_coding_roadmap.md` 中的里程碑 2：实现带会话隔离的行程 CRUD 与日历授权、带停止/重试能力的有界确定性演示规划器，以及对照 `docs/03_smarttrip_srs.md` 第 8 节的前端界面 UI-01 和 UI-02，并补齐对应的 pytest 验收测试。”*

---

## 里程碑 3：重规划、原子化接受、导出与模拟交接（对应 Sprint 3）

**目标：** 完整实现 `UC-07` 至 `UC-10`，补全人工审批闭环与零财务影响模拟回执。

* [ ] **3.1 重规划与差异对比（UC-07）：** 快照基准版本与锁定日程，检索替代方案（如更近的酒店 `H-09`），重算关联路线与总预算，全量校验并返回条目与费用差额（`+150 酒店, -100 市内交通 = 净增 +50`）。
* [ ] **3.2 原子化接受（UC-08）：** 重新校验约束与证据新鲜度；检查乐观锁 `base_version_id`（冲突返回 `409 VERSION_CONFLICT`）；支持 `Idempotency-Key`；旧版本转为 `Historical`。
* [ ] **3.3 HTML 与 ICS 导出（UC-09）：** 生成独立可读 HTML 行程单和符合 RFC-5545 规范、带显式时区与校验状态的 `.ics` 文件（不写入外部日历）。
* [ ] **3.4 模拟交接（UC-10）：** 实现 `SimulationPage`（`UI-04`），包含显式勾选确认、`CNY 0` 声明、幂等本地回执生成，以及证据过期/版本变更后的自动失效刷新机制。
* [ ] **3.5 前端界面 UI-03 与 UI-04：** 实现 `RevisionComparePage`（并排差异对比）与 `SimulationPage`。
* [ ] **3.6 验收测试：** 跑通 `AT-07`、`AT-08`（含双标签页并发冲突测试）、`AT-09`、`AT-10`。

> **可以直接发给 Claude 的 Prompt：**
> *“请继续实现里程碑 3：重规划与并排版本对比界面（UI-03）、带乐观锁与幂等键的原子化版本接受（UC-08）、HTML/ICS 导出（UC-09），以及仅限本地的模拟交接与回执（UI-04, UC-10）。并补充 AT-07 至 AT-10 的 pytest 验收测试。”*

---

## 里程碑 4：可选 LLM 智能体接入与质量门禁

**目标：** 在隐私脱敏与授权门禁后接入可选的 LangGraph / LLM 规划器，并验证第 7 节非功能性指标。

* [ ] **4.1 隐私脱敏与 LLM 规划器（NFR-A4, NFR-A6）：** 调用 LLM 前剥离所有 PII；强制校验 `model_consent == True`、最多 4 次模型调用与 `USD 0.10` 单次成本上限；模型失败或未配置时无缝降级至确定性演示规划器。
* [ ] **4.2 工具安全与对抗测试（NFR-S2）：** 验证后端自动拦截编造的选项 ID、禁止的工具调用（预订/支付/写日历）以及夹具文本中的提示词注入攻击。
* [ ] **4.3 场景评估与性能基准（NFR-A1, NFR-P1）：** 编写自动化场景测试脚本（覆盖可行、不可行、缺失/过期证据、汇率/时区边界、修订冲突）并压测 Calculation API 延迟（50 条目 $\le 300\text{ ms}$）。
* [ ] **4.4 无障碍与响应式打磨（NFR-U2, NFR-C1）：** 检查键盘焦点、ARIA 标签、对比度以及 `1366x768` 和 `390x844` 下的页面布局。

> **可以直接发给 Claude 的 Prompt：**
> *“现在进入里程碑 4：在严格遵守 `CLAUDE.md` 隐私脱敏、授权校验与 `$0.10` 成本上限的前提下，接入可选的 LLM 规划器并保证自动降级；随后补充工具安全对抗测试、多场景评估脚本以及计算 API 延迟基准测试。”*