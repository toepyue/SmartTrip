# SmartTrip 系统架构、数据库设计与 API 契约

本工程文档将 [`docs/srs.md`](srs.md) 中的需求转化为可直接落地的目录结构、SQLite 表结构、计算 API 契约、REST 接口列表与东京演示 Fixture 数据。

> **契约基线**：本文档与 `backend/app/calculation/schemas.py`、`frontend/src/types/smarttrip.ts`、`backend/app/adapters/fixtures/tokyo.json` 共同构成全组唯一交集，改动须按 [CONTRIBUTING.md](../CONTRIBUTING.md) 的规定通知使用方。后端启动后 `GET /openapi.json` 是可直接调用的可执行版本。

---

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
│   ├── pyproject.toml                  # FastAPI, Pydantic, SQLAlchemy, LangGraph, pytest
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
│   │   │   ├── llm_planner.py          # 可选 LangGraph + 脱敏 LLM 规划器
│   │   │   └── orchestrator.py         # 强制执行 12 次调用/2 次修复/90s/$0.10
│   │   ├── api/                        # REST 路由层
│   │   │   ├── deps.py                 # X-Session-Id 归属权校验 (NFR-S1)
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
        ├── api/client.ts               # 强类型 API 客户端 + 自动附带 X-Session-Id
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

1. **`trips`（行程主表）**
   * `id` (UUID, PK)、`owner_session_id` (TEXT, 索引)、`title` (TEXT)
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
   * `items_json` (JSON：有序行程条目，含 `evidence_id` 与 `locked` 标志)
   * `validation_report_json` (JSON：`validate_itinerary` 完整输出)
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
   * `id` (UUID, PK)、`trip_id` (FK)、`session_id` (TEXT)、`event_type` (TEXT)
   * `metadata_json` (JSON — 严禁包含敏感 Prompt 或 PII)、`created_at` (UTC)

---

## 3. Calculation API 契约（`backend/app/calculation/`）

### 3.1 `POST /api/v1/calculation/budget`（`calculate_budget`）
**请求示例：**
```json
{
  "base_currency": "CNY",
  "confirmed_budget": "5000.00",
  "lines": [
    {
      "item_id": "item-1",
      "category": "transport",
      "quantity": 1,
      "unit_price": "1800.00",
      "currency": "CNY",
      "evidence_id": "T-12"
    }
  ],
  "fx_rates": {
    "CNY": { "rate": "1.0", "evidence_id": "FX-BASE", "observed_at": "2026-11-16T00:00:00Z" },
    "JPY": { "rate": "0.048", "evidence_id": "FX-01", "observed_at": "2026-11-16T00:00:00Z" }
  }
}
```
**响应示例：**
```json
{
  "status": "pass",
  "error_code": null,
  "base_currency": "CNY",
  "line_totals": [{ "item_id": "item-1", "amount_base": "1800.00" }],
  "category_totals": { "transport": "1800.00", "lodging": "1800.00", "local": "300.00", "meals": "600.00", "contingency": "300.00" },
  "grand_total": "4800.00",
  "headroom": "200.00"
}
```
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
| `POST /api/v1/trips/{id}/inputs/confirm` | UC-01 | 确认并保存新的输入版本 |
| `POST /api/v1/trips/{id}/consent` | UC-02 / UC-11 | 更新日历/模型授权状态并预览导入的忙碌时段 |
| `GET /api/v1/trips` / `DELETE /api/v1/trips/{id}` | UC-11 | 列出当前会话拥有的行程 / 级联删除行程与关联数据 |
| `GET /api/v1/trips/{id}/options` | UC-03 | 每类搜索并返回最多 3 个带 `MOCK` 标签的候选选项 |
| `POST /api/v1/trips/{id}/runs/generate` | UC-04 | 启动有界生成运行（每个行程同时仅限 1 个活跃运行） |
| `POST /api/v1/trips/{id}/runs/replan` | UC-07 | 基于 `base_version_id` 启动有界重规划 |
| `GET /api/v1/trips/{id}/runs/{run_id}` | UC-12 | 轮询运行状态、调用计数、成本与进度 |
| `POST /api/v1/trips/{id}/runs/{run_id}/stop` | UC-12 | 中止活跃运行（2 秒内停止调度新调用） |
| `GET /api/v1/trips/{id}/versions/{ver_id}` | UC-06 | 查看方案明细、证据溯源与校验报告 |
| `POST /api/v1/trips/{id}/versions/{ver_id}/accept` | UC-08 | 原子化接受版本（携带 `base_version_id` 与 `Idempotency-Key`） |
| `POST /api/v1/trips/{id}/versions/{ver_id}/reject` | UC-08 | 标记候选版本为已拒绝，保持当前已接受版本不变 |
| `GET /api/v1/trips/{id}/versions/{ver_id}/export?format=html\|ics` | UC-09 | 下载独立 HTML 行程单或 RFC-5545 ICS 文件 |
| `POST /api/v1/trips/{id}/simulations` | UC-10 | 幂等创建本地模拟回执（`actual_charge = "0.00"`） |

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