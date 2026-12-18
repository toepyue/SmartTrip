# CLAUDE.md — SmartTrip 项目上下文与 Vibe Coding 规范

本文件为 Claude 在开发 **SmartTrip**（系统分析与设计 第10组）时必须遵守的权威开发指南。在修改架构、数据模型或核心业务逻辑前，请务必先阅读 `docs/srs.md` 与 `docs/03-data-and-api-contracts.md`。

---

## 1. 项目定位与 MVP 硬性边界

**SmartTrip** 是一款旅行规划智能体（Agent）Web 应用，能够在预算、时间、固定日程和个人偏好等约束下，生成、确定性校验并安全重规划“有据可查（evidence-backed）”的行程方案（单人、单目的地、至少 1 天，天数不设上限），同时始终将决策权保留在用户手中。

### 绝对不可违反的 MVP 边界
* **严禁真实预订、支付、取消订单或写入外部日历。** 所有交易类交互最终只生成本地的**模拟回执（Simulation Receipt）**，实际扣费必须为 `CNY 0`，且明确标注 `MOCK`。
* **数据来源：** 东京演示使用受控本地夹具并标注 `MOCK`。实时航班入口使用 SerpApi 的 Google Flights 单程组合或 Ignav 往返报价并标注 `LIVE`。模型仅可选取已核实的报价，模型生成的游玩建议单独展示。
* **大语言模型（LLM）绝不作为数学计算、时区判断、可行性校验或权限控制的权威：**
  * 所有预算汇总、汇率换算、时间冲突检测、换乘缓冲时间和证据过期检查，必须由确定性的 **Calculation API（计算接口）**（`backend/app/calculation/`）完成。
  * Agent / LLM 严禁编造不存在的选项 ID、价格或时长，严禁为了强行通过校验而擅自放宽硬约束（如移动固定会议、提高预算上限、漏掉必需的过夜住宿）。
* **确定性演示降级路径（Deterministic Demo Fallback）：** 即使未配置 LLM API Key，或用户拒绝向模型提供方共享数据，整个应用也必须能通过带有清晰标识的“确定性演示规划器”端到端完整运行。

---

## 2. 技术栈

* **前端：** React 18+、TypeScript、Vite、Tailwind CSS。需满足无障碍要求（键盘导航与可见焦点、持久表单标签、普通文本对比度 $\ge 4.5:1$、兼容 `1366x768` 与 `390x844` 分辨率）。注：SRS 规定 MVP 界面面向英文展示，核心状态标签（如 `Valid against evidence`、`Needs attention`、`MOCK`、`LOCKED`）请保持英文一致。
* **后端：** Python 3.11+、FastAPI、Pydantic v2、SQLAlchemy / SQLite（`smarttrip.db`）。
* **技术/计算 API（Calculation API）：** 独立的确定性 Python 模块，同时通过 `/api/v1/calculation/*` 暴露。金额计算必须使用 Python `decimal.Decimal` 与 `ROUND_HALF_UP`（**严禁使用 `float` 处理金额**）；时间必须使用 `zoneinfo.ZoneInfo`（IANA 时区 + UTC 瞬时存储）。
* **Agent 编排器：** LangGraph（或清晰的状态机编排器 + 可选 LLM 适配器），强制执行 **运行边界（Run Envelope）**：
  * 单次运行最多 **12 次** 外部/适配器/模型调用（其中最多 **4 次** LLM 调用）。
  * 首次生成候选方案后最多 **2 次** 修复尝试（repair attempts）。
  * 硬超时 **90 秒**；单次运行成本上限 **USD 0.10**。
* **测试：** `pytest`（后端 + 计算契约测试 + 验收测试套件），Vitest / Playwright（前端）。

---

## 3. 不可妥协的业务规则（速查）

1. **BR-01（成本计算）：** 每条明细按 $\text{数量} \times \text{单价} \times \text{基础货币汇率}$ 计算，使用十进制四舍五入（`ROUND_HALF_UP`）保留至基础货币最小单位；对已舍入的明细（含显式餐饮与应急预留）仅求和一次。$\text{预算余量 (headroom)} = \text{确认预算} - \text{总计}$。缺少汇率返回 `UNKNOWN_FX`（**绝不能默认为 0**）。
2. **BR-02（时间规则）：** 时间戳以 UTC 瞬时存储，附带 IANA 时区标识符用于展示。拒绝有歧义或不存在的本地时间、时间重叠以及超出行程起止边界的条目。
3. **BR-03（换乘缓冲）：** $\text{下一项开始时间} \ge \text{上一项结束时间} + \text{有据可查的路线耗时} + \text{声明的缓冲时间}$。默认市内缓冲为 **15 分钟**；机场环节需使用 fixture 指定的处理缓冲时间。
4. **BR-04（硬约束与软偏好）：** 固定日程、确认预算和必需的过夜住宿属于**硬约束**（违反即判定 `Invalid`）。软偏好未满足仅产生警告（Warning）。只有用户本人能修改硬约束。
5. **BR-05（证据溯源与过期策略）：** 每个带价格或时间的选项都必须有 `source_id`、`observed_at`、`mode="MOCK"` 和过期校验（交通/住宿：**30 分钟**，路线/天气：**60 分钟**，汇率：**24 小时**）。必须使用可注入的受控时钟（controlled clock）以支持确定性测试。
6. **BR-06（原子化接受与版本控制）：** 只有状态为 `Valid against evidence` 的候选版本才可被接受。接受操作必须重新执行校验、检查证据新鲜度，并做乐观锁版本检查（`base_version_id` 不匹配返回 `409 VERSION_CONFLICT`）。拒绝、取消或失败的运行绝不能修改当前已接受的版本。

---

## 4. 编码与工程约定

* **禁止用浮点数算钱：** Python 端一律使用 `Decimal`，JSON 接口中使用字符串表示精确金额（如 `"4800.00"`）。
* **会话隔离与归属权校验（NFR-S1）：** 每个行程相关接口都必须从服务端登录会话取得用户 ID，校验该账号是否拥有目标 `trip_id`，未登录返回 `401`，跨账号读取返回 `404`。
* **幂等性（Idempotency）：** 版本接受（`UC-08`）与模拟确认（`UC-10`）必须支持 `Idempotency-Key`，确保重复点击不会生成重复版本或重复回执。
* **隐私最小化（NFR-A6）：** 向 LLM 发送任何数据前，必须经过严格的脱敏过滤器（剔除姓名、会议标题、参会人、邮箱、证件、支付信息、精确家庭住址）并校验 `trip.model_consent == True`。
* **清晰的状态反馈：** 不得静默吞掉异常；缺失证据或无法验证时一律映射为 `Needs attention` 并给出可操作的原因说明。

---

## 5. 推荐的 Claude 协作开发流程

1. **先读文档再写代码：** 动手前先查阅 `docs/03-data-and-api-contracts.md` 中的精确数据结构与接口定义；分工见 `docs/04-team-responsibilities.md`，任务与检查点见 `docs/05-development-plan.md`。
2. **按开发计划推进：** 遵循 `docs/05-development-plan.md` 的里程碑（M1 计算内核与夹具 → M2 行程管理与确定性规划器 → M3 重规划/接受/导出 → M4 可选 LLM 与质量门禁）。进度落后时按文档中的裁剪规则降范围，不要全组硬扛。
3. **每完成一个里程碑立即验收：** 运行 `pytest` 并验证对应的 `AT-01` ~ `AT-12` 验收用例，全部通过后再进入下一阶段。