# SmartTrip 系统架构、数据库设计与 API 契约

本工程文档将 [`docs/srs.md`](srs.md) 中的需求转化为可直接落地的目录结构、SQLite 表结构、计算 API 契约、REST 接口列表与东京演示 Fixture 数据。

> **契约基线**：本文档与 `backend/app/calculation/schemas.py`、`frontend/src/types/smarttrip.ts`、`backend/app/adapters/fixtures/tokyo.json` 共同构成全组唯一交集，改动须按 [CONTRIBUTING.md](../CONTRIBUTING.md) 的规定通知使用方。后端启动后 `GET /openapi.json` 是可直接调用的可执行版本。

---

## 实时航班行程

网页使用 `POST /api/v1/flight-itineraries/agent`。每轮携带账号会话、UUID 格式的 `Idempotency-Key`、`message`、设备 IANA 时区 `timezone` 和 `model_consent: true`。收到 `kind: clarification` 时显示 `question`，下轮回传 `context` 和 `last_question`。收到 `kind: planned` 时按 `trip_id`、`version_id` 打开行程。航线与日期明确后自动查两个单程，按直飞和人民币往返机票上限筛选。成功生成的一轮记录两次 DeepSeek 调用和两次航班查询；之前仅用于追问的轮次不计入生成记录。完成后的同键重试复用原结果。

结构化客户端仍可向 `POST /api/v1/flight-itineraries` 提交出发地 `origin`、目的地 `destination`、当地起飞日期 `start_date`、返程当地起飞日期 `end_date` 和可选的 `model_consent`（默认 false）。请求带 UUID 格式的 `Idempotency-Key`。成功返回 201 和 `trip_id`、`run_id`、`version_id`，继续使用原版本查看、接受和导出接口。实时证据标记为 `LIVE`，保留供应商查询 ID、航段、票价和观测时间。行程支出只含分别查询的两张单程票；未提供预算上限时 `headroom` 为 null。

查询无去程、无返程或时间无法衔接时返回 422；供应商不可用、无额度或未配置时返回 503；报价或模型结果无法核实时返回 502。失败时不写入候选版本。东京夹具的生成与重规划接口继续用于演示。

## 个人账号接口

王的页面通过 Vite 的同源 /api 代理访问后端。注册、登录提交 JSON `{"username":"…","password":"…"}`，成功响应仅含 `id` 和 `username`。用户名支持字母（含中文）、数字、下划线，规范化后 3–32 个字符且忽略大小写。密码 10–128 个字符。以下四个接口已实现。

| 接口 | 成功 | 常见错误 |
|---|---|---|
| `POST /api/v1/auth/register` | 201，注册并自动登录 | 400 INVALID_INPUT，409 USERNAME_TAKEN |
| `POST /api/v1/auth/login` | 200，签发新会话 | 401 INVALID_CREDENTIALS |
| `GET /api/v1/auth/me` | 200，当前账号 | 401 AUTH_REQUIRED |
| `POST /api/v1/auth/logout` | 204，撤销当前会话并清除 Cookie | 重复退出也返回 204 |

浏览器随请求发送 HttpOnly Cookie（路径 `/api`、SameSite=Lax，HTTPS 下启用 Secure）。会话有效七天。服务端从 Cookie 得到用户 ID，持久层按 `owner_user_id` 过滤。所有行程读写、版本、运行、导出都应复用此检查。现已实现 `GET /api/v1/trips`（个人行程数组）与 `GET /api/v1/trips/{trip_id}`（单条），每项含 `id`、`title`、`start_date`、`end_date`（`YYYY-MM-DD`）。日期取已接受方案所对应的输入版本；没有已接受方案时取最新确认的输入；尚未确认输入时两者均为 `null`。缺有效会话返回 401，其他账号的行程与不存在的行程均返回 404。

**行程改名（My trips，P2 → 前端）**

登录后调用 `PATCH /api/v1/trips/{trip_id}`，路径用列表项的 `id`。请求体只接受 `{"title":"东京出差 · 11月"}`。去掉首尾空白后须为 1–80 个字符，允许重名。成功返回 200 和更新后的 `{"id":"<原行程 ID>","title":"东京出差 · 11月"}`。改名不创建输入或方案版本，不改变目的地。未改名时标题随确认的目的地更新，手动改名后再次确认保留自定义标题。

前端可在 `frontend/src/api/trips.ts` 复用已有的 `api`，从 `../types/smarttrip` 导入 `RenameTripRequest` 和 `TripSummary` 类型。

```ts
export function renameTrip(tripId: string, body: RenameTripRequest): Promise<TripSummary> {
  return api<TripSummary>(`/api/v1/trips/${encodeURIComponent(tripId)}`, {
    method: 'PATCH', body: JSON.stringify(body),
  })
}
```

在 `TripsListPage.tsx` 的行程链接旁加独立的重命名按钮。保存时调用 `await renameTrip(trip.id, { title })`，成功后重新请求列表以保持按标题排序。400 `INVALID_INPUT` 提示检查标题，401 `AUTH_REQUIRED` 重新登录，404 `NOT_FOUND` 刷新列表。失败时保留原名。

联调时使用真实后端（`VITE_USE_MOCK=false`）。同账号创建两条 Tokyo，只改其中一条，刷新页面并重新确认输入，检查只有目标行程保留新标题。空白标题应返回 400，换账号改同一 ID 应返回 404，退出后应返回 401。

**从原方案重新填写（Plan again）**

`GET /api/v1/trips/{trip_id}/versions/{version_id}/input` 按方案绑定的输入版本读取，返回 `inputs/current` 同形字段及可空的 `raw_goal`。未登录返回 401，跨账号、行程与方案不匹配或版本不存在返回 404。读取不会切换当前输入版本。

前端按账号、行程和方案版本保存浏览器草稿，优先恢复本机修改，没有草稿时按上述接口取回原输入，固定日程按行程时区展示。Replan 追加的偏好保存在本机。草稿在 24 小时后失效，退出登录时清理，不保存授权勾选。Plan again 提交时创建独立行程，原方案不变。New trip 从空白开始。

行程录入页使用 `GET /api/v1/trips/{trip_id}/inputs/current` 恢复当前已确认的表单，响应包含确认请求的全部字段及 `trip_id`、`input_version_id`、`version_num`、`status`。尚未确认时返回 `409 INPUT_NOT_CONFIRMED`。

`POST /api/v1/trips/{trip_id}/consent` 接受布尔字段 `calendar_consent` 和 `model_consent`，至少提供一个，省略的授权维持原值。响应含行程 ID、两项授权和 `busy_slots`。当前预览仅返回已确认东京行程日期内的 MOCK 忙碌块，撤销后返回空数组，手动录入的固定日程仍可查看。`DELETE /api/v1/trips/{trip_id}?confirm=true` 确认删除行程及关联记录，成功返回 204。未确认删除时返回 `400 INVALID_INPUT`。

## 首轮联调

[首轮接口规范 v1.3](../SmartTrip_首轮开发接口规范_v1.3.docx)按页列出字段、HTTP 状态和错误体。[东京三例 JSON](examples/tokyo-first-round.json)提供可直接读取的请求、候选和响应。端点作者在同一次变更中更新契约和样例，孙协调数据字段，王同步前端类型。

| 交接 | 调用与返回 |
|---|---|
| 王 → 孙 | `POST /api/v1/trips` 返回 201 和 `trip_id`，`POST /api/v1/trips/{trip_id}/inputs/confirm` 返回 200 和 `input_version_id`。所有行程请求携带用户登录 Cookie。 |
| 王 → 唐 | `POST /api/v1/trips/{trip_id}/runs/generate` 只传 `{"input_version_id":"<上一步真实 ID>"}`，返回 202、`Queued` 和 `run_id`。用 `GET /api/v1/trips/{trip_id}/runs/{run_id}` 每秒轮询；运行中可 `POST` 同一路径下的 `/stop`。 |
| 唐 ↔ 孙 | 唐用 `get_confirmed_input(db, user_id, trip_id, input_version_id)` 读输入，再用自己维护的适配器入口 `load_demo_options(origin, destination, start_date, end_date, timezone)` 读候选。唐在进程内调用三个计算函数，将 `{items, validation, evidence}` 交给孙的 `finish_candidate(db, user_id, trip_id, run_id, draft)`，一次保存并返回终态 Run。唐的 `GET /options` 使用同一批候选。 |
| 王 → 孙的持久层 | 王实现 `GET /api/v1/trips/{trip_id}/versions/{version_id}`，内部调用 `get_version(db, user_id, trip_id, version_id)`。页面展示 `validation.budget`、`validation.schedule`、行程项和版本证据快照。另实现 `GET /api/v1/trips/{trip_id}/versions`，返回 `{trip_id, current_accepted_version_id, versions:[{version_id, version_num, state, validation_status, created_at}]}`，按 `version_num` 从新到旧，无版本时为空数组；从 My trips 打开行程与接受版本时的 `base_version_id` 依赖此接口。 |

航班按行程时区的当地日期筛选，首尾日期均包含在内。必须有抵达时间，已知的起飞时间也须在区间内。无匹配时，候选接口返回空的 `transport` 数组；生成和重规划接口返回 HTTP 422（`NO_MATCHING_FLIGHTS`），并提示修改日期或目的地。此时不创建运行或版本。

### 三人如何用同一份 JSON

顶层 `create_request`、`confirm_request` 和对应的 `*_response` 供录入页使用。`cases` 下每例都是自包含对象。孙维护东京原始数据和三例的基准值。唐用 `options`（DemoOptions）验证适配器输出，用 `validate_request` 测计算，王用 `queued_run → terminal_run → version_response` 模拟页面。选中某例后，所有人都取同一个键。真实 ID、版本号和调用计数以实际响应为准，样例的固定 ID 仅用于模拟。版本的 `validation.status` 与任务的 `status` 是两个字段。

| 键 | 输入差异 | 运行终态 / 版本报告 | 可检查的字段 |
|---|---|---|---|
| `baseline` | T-12、H-07，两晚住宿，CNY 基准汇率可用 | `Completed` / `Valid against evidence` | `grand_total="4800.00"`、`headroom="200.00"` |
| `transfer_conflict` | 交通仅有 T-99，11 月 17 日东京 09:40 到达 | `Needs attention` / `Invalid` | `BR-03.transfer=fail`，09:40 + 45 分钟 + 15 分钟 = 10:40，会议仍为 10:00、`locked=true` |
| `missing_fx` | 去掉 `CNY → CNY`，保留 JPY 汇率 | `Needs attention` / `Needs attention` | 预算 `unknown / UNKNOWN_FX`，总额、余量为 JSON `null` |

三例都保存候选并返回 `version_id`；业务不可行也要展示原因。其他已取消或失败且无版本的运行只显示运行状态与原因。样例中的 `R-T99` 是计算契约测试专用的 45 分钟路线证据。`R-09` 仍是 H-07 到办公室的路线。样例中的估算餐费与应急金在 `assumptions` 说明。

### 规划接口（已实现）

`GET /api/v1/trips/{trip_id}/options` 要求输入已确认（否则 `409 INPUT_NOT_CONFIRMED`），返回与规划器相同的 `DemoOptions`；`SMARTTRIP_DEMO_CASE` 同时作用于该接口与生成运行。

`POST /api/v1/trips/{trip_id}/runs/generate` 请求仅含 `input_version_id`，成功返回 `202` 和 `Queued` 快照，后台只调度一次。`GET /runs/{run_id}` 用于轮询；`POST /runs/{run_id}/stop` 将活跃运行转为 `Canceled`，终态重复停止返回原状态。同一行程存在 `Queued`/`Running` 运行时返回 `409 RUN_ACTIVE`；输入已被替换返回 `409 INPUT_VERSION_CONFLICT`；跨账号统一 `404 NOT_FOUND`。baseline 终态为 `Completed`，外部调用计数 1、模型调用 0；后两例为 `Needs attention`，仍保存可审阅的候选版本。

`POST /api/v1/trips/{trip_id}/runs/replan`（UC-07）请求体为 `{"base_version_id": "<基准版本 UUID>", "preferences": ["shorter commute"]}`，同样返回 `202` + `Queued` 快照并复用上述轮询/停止/409 语义。新候选版本的 `base_version_id` 指向基准版本（`GET /versions/{ver_id}` 会返回该字段），供 UI-03 并排对比；当前已接受版本不变，仅通过 UC-08 接受后切换。确定性路径目前只支持一个偏好变更：`"shorter commute"`（东京 demo 中由 H-07 通勤 45 分钟切换至 H-09 通勤 20 分钟，酒店 +150 / 市内交通 −100 / 净增 +50）。

### 运行边界与可选 LLM（M4）

RunEnvelope 由 `agent/orchestrator.py` 统一强制：外部/适配器调用 ≤ 12、模型调用 ≤ 4、修复 ≤ 2、硬超时 90 秒、单次运行成本 ≤ USD 0.10，任一超限抛 `RunEnvelopeExceeded` 并将运行标记为 `Needs attention`。默认编排器为 `LlmPlanner(client=None)`：未配置模型客户端或 `trip.model_consent=False` 时**自动走确定性规划器**，全程可演示。注入 `ModelClient`（如 `MockModelClient`）且授权时，编排器在发送前经 `services/privacy.py` 脱敏（剔除会议标题、精确地点、邮箱、证件/卡号），LLM 只返回一条非权威偏好建议，预算/时间/可行性仍由 Calculation API 判定；任何模型失败同样降级到确定性路径。

### 切换到真实联调

唐在适配器入口支持可选环境变量 `SMARTTRIP_DEMO_CASE`。指定上述三个键之一时，读取 JSON 对应的 `options` 并采用 `clock_utc`；未设置时沿用项目默认夹具。给规划器的选项已经限定，三例可重复触发。切换场景只需在后端终端改值并重启。生成请求体保持相同，后端自己生成运行、报告、版本和快照。

```powershell
# 后端终端，在 backend 目录并已安装项目依赖
$env:SMARTTRIP_DEMO_CASE = 'baseline'
python -m uvicorn app.main:app --reload
```

```powershell
# 前端终端，在 frontend 目录
pnpm run dev
```

确认 `/health` 和 `/openapi.json` 可用且已挂载本轮路由。王关闭页面模拟，以同一账号登录后操作录入和结果两页。依次将变量改为 `transfer_conflict`、`missing_fx` 并重启后端，逐次生成新运行。保留响应和页面上的实际 ID 作为[首轮验收证据](05-development-plan.md#第一次联调)。

## 1. 推荐项目目录结构

```text
smarttrip/
├── CLAUDE.md                           # Claude Code 专属规范文件
├── docs/
│   ├── 01_course_brief.md              # 课程作业要求
│   ├── 02_project_overview_and_analysis.md # 项目背景与问题分析
│   ├── 03_smarttrip_srs.md             # 完整 SRS 需求规格
│   ├── 04_architecture_and_api_contracts.md # 架构与接口契约（本文档）
│   └── 05_vibe_coding_roadmap.md       # 分阶段开发清单与 Prompt
├── backend/
│   ├── pyproject.toml                  # FastAPI, Pydantic, SQLAlchemy, pytest
│   ├── app/
│   │   ├── main.py                     # FastAPI 入口与 CORS 配置
│   │   ├── config.py                   # 环境变量、受控时钟、运行上限配置
│   │   ├── db/
│   │   │   ├── database.py             # SQLite 连接与 Session
│   │   │   └── models.py               # ORM 数据模型
│   │   ├── calculation/                # [F-01] 确定性计算 API
│   │   │   ├── schemas.py              # 强类型输入输出契约
│   │   │   ├── budget.py               # BR-01 Decimal 四舍五入逻辑
│   │   │   ├── schedule.py             # BR-02/03/04 时区、重叠、换乘缓冲
│   │   │   └── validator.py            # validate_itinerary 综合校验器
│   │   ├── adapters/                   # Mock-First 只读外部服务适配器
│   │   │   ├── base.py                 # 工具白名单与证据溯源封装
│   │   │   ├── fixtures/               # JSON 夹具数据集（tokyo.json 等）
│   │   │   ├── calendar_adapter.py     # 日历忙闲适配器
│   │   │   ├── travel_adapter.py       # 交通与住宿适配器
│   │   │   ├── route_adapter.py        # 路线耗时与天气适配器
│   │   │   └── fx_adapter.py           # 带日期汇率适配器
│   │   ├── agent/                      # 有界 ReAct 编排器
│   │   │   ├── state.py                # TripState 与 RunEnvelope 计数器
│   │   │   ├── deterministic_planner.py# 确定性演示规划器（无需 LLM Key）
│   │   │   ├── llm_planner.py          # M4 可选脱敏 LLM；首轮采用显式状态机
│   │   │   └── orchestrator.py         # 强制执行 12 次调用/2 次修复/90s/$0.10
│   │   ├── api/                        # REST 路由层
│   │   │   ├── deps.py                 # 服务端登录账号归属校验 (NFR-S1)
│   │   │   ├── trips.py                # UC-01, UC-02, UC-11
│   │   │   ├── planning.py             # UC-03, UC-04, UC-07, UC-12
│   │   │   ├── calculation.py          # UC-05 (/api/v1/calculation/*)
│   │   │   ├── versions.py             # UC-06, UC-08, UC-09 (HTML/ICS 导出)
│   │   │   └── simulation.py           # UC-10 模拟交接
│   │   └── services/
│   │       ├── export_service.py       # 独立 HTML 与 RFC-5545 ICS 生成器
│   │       └── privacy.py              # LLM 调用前的 PII 脱敏器
│   └── tests/
│       ├── test_calculation_contracts.py
│       ├── test_acceptance_at01_to_at12.py
│       └── test_security_and_boundaries.py
└── frontend/
    ├── package.json                    # React, TS, Vite, Tailwind, Lucide
    └── src/
        ├── api/client.ts               # 强类型 API 客户端 + 发送登录 Cookie
        ├── types/smarttrip.ts          # 共享 TypeScript 类型定义
        ├── pages/
        │   ├── TripsListPage.tsx       # UC-11 我的行程与删除
        │   ├── TripInputPage.tsx       # UI-01 行程录入与隐私授权
        │   ├── ItineraryPage.tsx       # UI-02 行程时间轴、证据与导出
        │   ├── RevisionComparePage.tsx # UI-03 版本对比与接受
        │   └── SimulationPage.tsx      # UI-04 模拟确认与本地回执
        └── components/
            ├── EvidenceDrawer.tsx      # 来源 ID、观测时间、过期时间、MOCK 标签
            ├── ValidationBanner.tsx    # Valid / Invalid / Needs attention 横幅
            └── RunProgressBar.tsx      # 1 秒内进度反馈 + 停止按钮 (UC-12)
```

---

## 2. SQLite 核心数据表设计

七张行程业务表之外，`users` 保存稳定账号 ID、显示名、唯一规范化用户名和加盐密码摘要；`login_sessions` 保存令牌摘要、所属账号 ID 和绝对到期时间。

1. **`trips`（行程主表）**
   * `id` (UUID, PK)、`owner_user_id` (FK → users.id, 索引)、`title` (TEXT)
   * `title_is_custom` (BOOL, 默认 False)，手动改名后为 True，旧库启动时自动补列
   * `raw_goal` (TEXT, 可空)，用于保留创建时的目标，结构化输入在确认时另存版本
   * `current_input_version_id` (UUID, 可空)
   * `current_accepted_version_id` (UUID, 可空)
   * `model_consent` (BOOL, 默认 False)、`calendar_consent` (BOOL, 默认 False)
   * `created_at`、`updated_at` (UTC ISO8601)

2. **`trip_input_versions`（版本化用户输入表）**
   * `id` (UUID, PK)、`trip_id` (FK)、`version_num` (INT)、`status` (`pending` | `confirmed`)
   * `raw_goal` (TEXT)、`origin` (TEXT)、`destination` (TEXT)
   * `start_date`、`end_date` (DATE，最长 7 天)、`timezone` (IANA 字符串，如 `Asia/Tokyo`)
   * `budget_amount` (TEXT/Decimal)、`currency` (TEXT，如 `CNY`)
   * `fixed_events_json` (JSON 数组：`{id, title, start_utc, end_utc, tz, location, locked: true}`)
   * `preferences_json` (JSON 数组：软偏好列表)
   * `created_at` (UTC)

3. **`evidence_snapshots`（证据快照表）**
   * `id` (UUID, PK)、`trip_id` (FK)、`source_id` (TEXT，如 `T-12`、`H-07`、`R-04`、`FX-01`)
   * `category` (`transport` | `lodging` | `route` | `weather` | `fx` | `calendar`)
   * `mode` (TEXT，MVP 恒为 `"MOCK"`)
   * `payload_json` (JSON：价格、币种、时刻、耗时、位置、入住/退房规则)
   * `observed_at` (UTC)、`expires_at` (UTC)

4. **`itinerary_versions`（行程版本表）**
   * `id` (UUID, PK)、`trip_id` (FK)、`version_num` (INT)
   * `base_version_id` (UUID, 可空)、`input_version_id` (FK)、`run_id` (FK, 可空)
   * `state` (`Candidate` | `Accepted` | `Rejected` | `Historical`)
   * `validation_status` (`Pending` | `Valid against evidence` | `Invalid` | `Needs attention`)
   * `items_json` (JSON：有序行程条目，含 `evidence_ids` 与 `locked` 标志)
   * `validation_report_json` (JSON：`validate_itinerary` 完整输出)
   * `evidence_snapshot_ids_json` (JSON：本版本的快照主键，按提交顺序读取)
   * `idempotency_key` (TEXT，行程内唯一，可空)
   * `created_at`、`accepted_at` (UTC)

5. **`agent_runs`（Agent 运行记录表）**
   * `id` (UUID, PK)、`trip_id` (FK)、`input_version_id` (FK)、`base_version_id` (UUID, 可空)
   * `planner_mode` (`deterministic_demo` | `llm_react`)
   * `status` (`Queued` | `Running` | `Completed` | `Needs attention` | `Failed` | `Canceled`)
   * `external_calls_count` (INT，上限 12)、`model_calls_count` (INT，上限 4)、`repair_attempts` (INT，上限 2)
   * `estimated_cost_usd` (TEXT/Decimal，上限 0.10)、`failure_reason` (TEXT, 可空)
   * `tool_logs_json` (JSON：精简调用摘要)、`started_at`、`finished_at` (UTC)

6. **`simulation_receipts`（本地模拟回执表）**
   * `id` (UUID, PK)、`trip_id` (FK)、`itinerary_version_id` (FK)
   * `action_type` (TEXT，如 `simulate_hotel_selection`)、`option_source_id` (TEXT)
   * `idempotency_key` (TEXT, UNIQUE)
   * `disclosed_amount` (TEXT/Decimal)、`currency` (TEXT)、`actual_charge` (TEXT，恒为 `"0.00"`)
   * `acknowledged` (BOOL，必须为 True)、`created_at` (UTC)

7. **`audit_logs`（最小化审计日志表）**
   * `id` (UUID, PK)、`trip_id` (FK)、`user_id` (FK → users.id)、`event_type` (TEXT)
   * `metadata_json` (JSON — 严禁包含敏感 Prompt 或 PII)、`created_at` (UTC)

---

## 3. Calculation API 契约（`backend/app/calculation/`）

### 3.1 `POST /api/v1/calculation/budget`（`calculate_budget`）
请求和配套响应取自[共享样例](examples/tokyo-first-round.json)的 `cases.baseline.validate_request.budget` 和 `cases.baseline.version_response.validation.budget`。五笔费用为 1800、1800、300、600、300 元，总额 4800.00、余量 200.00。将键换为 `missing_fx` 即可读取缺汇率的整对请求与响应。

*错误码定义：* `UNKNOWN_FX`（status=`unknown`）、`INVALID_INPUT`（HTTP 400）、`OVER_BUDGET`（status=`fail`）、`MISSING_PRICE`（status=`unknown`）。

### 3.2 `POST /api/v1/calculation/schedule`（`check_schedule`）
* 校验 UTC 时间与 IANA 时区（歧义/不存在的本地时间返回 `INVALID_TIME`）。
* 校验行程起止边界（`start_date` 至 `end_date`）。
* 校验固定日程与其他条目之间的时间重叠。
* 校验换乘可行性：`next.start_utc >= prev.end_utc + route_duration_min + buffer_min`（默认 `buffer_min = 15`，机场环节使用夹具指定值）。
* 校验酒店是否覆盖每个必需过夜日期并满足入住/退房窗口。
* 返回逐条规则状态（`pass` | `fail` | `unknown`）及 `affected_item_ids`。缺少路线耗时返回 `INCOMPLETE_EVIDENCE`（`unknown`）。

### 3.3 `POST /api/v1/calculation/validate`（`validate_itinerary`）
* 组合调用 `calculate_budget`、`check_schedule` 及 **BR-05 证据新鲜度检查**（基于受控时钟：交通/住宿 $\le 30$ 分钟，路线/天气 $\le 60$ 分钟，汇率 $\le 24$ 小时）。
* 总体状态映射规则：
  * 任一强制规则 `fail` $\rightarrow$ `"Invalid"`
  * 否则任一强制规则 `unknown` $\rightarrow$ `"Needs attention"`
  * 全部强制规则 `pass` $\rightarrow$ `"Valid against evidence"`
* 返回 `input_hash`（规范化输入的 SHA-256），用于验证可复现性（`AT-05`）。

---

## 4. 核心 REST API 接口列表

| 方法与路径 | 对应用例 | 功能说明 |
| :--- | :--- | :--- |
| `POST /api/v1/trips` | UC-01 | 创建行程并将自然语言目标解析为待确认结构化字段 |
| `PATCH /api/v1/trips/{id}` | UC-11 | 修改本人行程标题，返回更新后的 id 和 title |
| `POST /api/v1/trips/{id}/inputs/confirm` | UC-01 | 确认并保存新的输入版本 |
| `POST /api/v1/trips/{id}/consent` | UC-02 / UC-11 | 更新日历/模型授权状态并预览导入的忙碌时段 |
| `GET /api/v1/trips` / `DELETE /api/v1/trips/{id}` | UC-11 | 列出当前会话拥有的行程 / 级联删除行程与关联数据 |
| `GET /api/v1/trips/{id}/options` | UC-03 | 每类搜索并返回最多 3 个带 `MOCK` 标签的候选选项 |
| `POST /api/v1/trips/{id}/runs/generate` | UC-04 | 启动有界生成运行（每个行程同时仅限 1 个活跃运行） |
| `POST /api/v1/trips/{id}/runs/replan` | UC-07 | 基于 `base_version_id` 启动有界重规划 |
| `GET /api/v1/trips/{id}/runs/{run_id}` | UC-12 | 轮询运行状态、调用计数、成本与进度 |
| `POST /api/v1/trips/{id}/runs/{run_id}/stop` | UC-12 | 中止活跃运行（2 秒内停止调度新调用） |
| `GET /api/v1/trips/{id}/versions` | UC-06 | 列出本行程版本（新到旧）与 `current_accepted_version_id` |
| `GET /api/v1/trips/{id}/versions/{ver_id}/input` | UC-01 | 读取方案关联的已确认输入和原始旅行目标 |
| `GET /api/v1/trips/{id}/versions/{ver_id}` | UC-06 | 查看方案明细、证据溯源与校验报告 |
| `POST /api/v1/trips/{id}/versions/{ver_id}/accept` | UC-08 | 原子化接受版本（携带 `base_version_id` 与 `Idempotency-Key`） |
| `POST /api/v1/trips/{id}/versions/{ver_id}/reject` | UC-08 | 标记候选版本为已拒绝，保持当前已接受版本不变 |
| `GET /api/v1/trips/{id}/versions/{ver_id}/export?format=html\|ics` | UC-09 | 下载独立 HTML 行程单或 RFC-5545 ICS 文件 |
| `POST /api/v1/trips/{id}/simulations` | UC-10 | 幂等创建本地模拟回执（`actual_charge = "0.00"`） |

**接受与拒绝（王，UC-08 / BR-06）**

`POST /api/v1/trips/{id}/versions/{ver_id}/accept`：请求头必带 `Idempotency-Key`，请求体 `{"base_version_id": "<当前已接受版本 ID>" | null}`（取自版本列表的 `current_accepted_version_id`）。成功返回 200 和完整 `Version`（`state="Accepted"`）；原已接受版本改为 `Historical`，行程的 `current_accepted_version_id` 指向新版本，三者在同一事务中完成。证据新鲜度按受控时钟 `demo_clock()` 判断。

| HTTP | error.code | 何时返回 |
|---|---|---|
| 400 | `INVALID_INPUT` | 缺少 `Idempotency-Key` 或请求体格式错误 |
| 409 | `VERSION_CONFLICT` | `base_version_id` 与当前已接受版本不一致（乐观锁） |
| 409 | `INPUT_VERSION_CONFLICT` | 该版本规划后行程输入已重新确认 |
| 409 | `VERSION_NOT_CANDIDATE` | 版本不是 `Candidate`（已接受、已拒绝或已成历史） |
| 409 | `IDEMPOTENCY_KEY_REUSED` | 同一 `Idempotency-Key` 已用于本行程的其他版本 |
| 422 | `NOT_VALID` | 校验状态不是 `Valid against evidence` |
| 422 | `EVIDENCE_EXPIRED` | 任一证据快照已过期，`message` 列出来源 ID |

同一 `Idempotency-Key` 重复接受同一版本时返回相同的 200 结果，不重复写入。

`POST /api/v1/trips/{id}/versions/{ver_id}/reject`：无请求体。`Candidate` 改为 `Rejected` 并返回 200 和 `Version`；对已拒绝版本重复调用返回相同结果；其他状态返回 `409 VERSION_NOT_CANDIDATE`。拒绝从不改变当前已接受版本。

**导出（王，UC-09）**

`GET /api/v1/trips/{id}/versions/{ver_id}/export?format=html|ics`，`format` 缺省为 `html`，其他值返回 `400 INVALID_INPUT`。响应带 `Content-Disposition: attachment; filename="smarttrip-trip-v<版本号>.<格式>"`。`html` 为 `text/html`，单文件、无外部资源与脚本，含状态、时间轴（当地时间）、预算、假设与证据来源及 `MOCK` 标识；`ics` 为 `text/calendar`，符合 RFC 5545（CRLF、75 字节折行、转义），固定偏移时区（如 `Asia/Tokyo`）带 `VTIMEZONE` 与 `TZID`，有夏令时的时区改用 UTC；每个行程项一个 `VEVENT`，`UID` 稳定，已接受版本为 `STATUS:CONFIRMED`，其余为 `TENTATIVE`。导出只生成文件，从不写入外部日历。

**模拟交接（王，UC-10 / AT-10）**

`POST /api/v1/trips/{id}/simulations`：请求头必带 `Idempotency-Key`，请求体 `{"version_id", "option_source_id", "acknowledged": true}`。只允许当前已接受版本，选项须为该版本证据中的酒店（`simulate_hotel_selection`，披露 `total`）或航班（`simulate_flight_selection`，披露 `price`）。新回执返回 201，同一 Key 重复提交返回 200 和原回执。回执含 `receipt_id`、`version_id`、`version_num`、`action_type`、`option_source_id`、`disclosed_amount`、`currency`、`actual_charge="0.00"`、`mode="MOCK"`、`external_sharing="none"`、`created_at`。错误：未勾选 `422 ACKNOWLEDGEMENT_REQUIRED`；非已接受版本 `409 VERSION_NOT_ACCEPTED`；选项不在本版本或类别不符 `422 INVALID_OPTION`；证据过期 `422 EVIDENCE_EXPIRED`；同一 Key 用于不同请求 `409 IDEMPOTENCY_KEY_REUSED`。只写本地 `simulation_receipts`，不向任何第三方发送请求。

---

## 5. 种子演示数据集（东京 Demo Fixture）

请在 `backend/app/adapters/fixtures/tokyo.json` 中内置以下精确数据，使 SRS 中的全部示例与验收测试（`AT-04`、`AT-05`、`AT-07`、`UI-01`–`UI-04`）开箱即用：

* **行程：** `Shanghai` $\rightarrow$ `Tokyo`，`2026-11-16` 至 `2026-11-18`，预算 `CNY 5,000`，固定日程：`2026-11-17 10:00-11:00 Asia/Tokyo`，地点 `Tokyo office`（`LOCKED`）。
* **交通：**
  * `T-12`：往返 `CNY 1,800`，首日 `12:30-16:30` 抵达。
  * `T-15`：往返 `CNY 2,200`，早班抵达。
  * `T-99`：会议当日 `09:40` 抵达（专门用于测试 `AT-05` 换乘失败：09:40 + 45 分钟 + 15 分钟缓冲 > 10:00）。
* **住宿：**
  * `H-07`：`CNY 1,800` / 2 晚（到办公室通勤 45 分钟，市内交通总计 `CNY 300`）。
  * `H-09`：`CNY 1,950` / 2 晚（到办公室通勤 20 分钟，市内交通总计 `CNY 200`）—— 专门用于 `AT-07` 与 `UI-03`（酒店 +150，交通 -100，净增 +50）。
* **路线：** `R-04`（机场 $\rightarrow$ H-07，60 分钟）、`R-08`（H-09 $\rightarrow$ Tokyo office，20 分钟）、`R-09`（H-07 $\rightarrow$ Tokyo office，45 分钟）。
* **餐饮与应急金：** 显式估算 `Meals: CNY 600`，`Contingency: CNY 300`。
* **汇率：** `FX-01`（`CNY -> CNY: 1.0`，`JPY -> CNY: 0.048`）。
