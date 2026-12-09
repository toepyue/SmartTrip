# SmartTrip 首轮开发接口规范

> **历史版本 v1.1。** 本页保留旧接口约定。当前开发请使用 [v1.3 接口规范（Word）](../SmartTrip_首轮开发接口规范_v1.3.docx)、[个人账号接口](03-data-and-api-contracts.md#个人账号接口)和[首轮开发计划](05-development-plan.md)。

> **v1.1**　适用流程：创建行程 → 确认输入 → 生成候选 → 校验预算与日程 → 查看结果。三名开发成员从自己的入口开始，统一使用本文件的东京样例。

**代码基线 `d59e8ed`。** 已有约定见 **团队分工**、**接口契约**、**计算模型**。

## 从哪里开始写

| 成员 | 首个提交 | 给下游的交付 |
|---|---|---|
| 孙琮贺 | 实现行程创建和输入确认；从东京夹具读出带来源的候选数据。 | 按[行程创建与输入确认](#行程创建与输入确认)返回 trip_id 和输入版本；按[东京数据从夹具到计算的映射](#东京数据从夹具到计算的映射)给唐同一份数据。挂载各业务路由。 |
| 唐独彪 | 先用[预算接口与完整样例](#预算接口与完整样例)、[日程校验与住宿记录](#日程校验与住宿记录)的 JSON 实现三个计算接口，用固定数据启动一次规划。 | 预算和日程返回可断言的结果；运行结束后返回可供王读取的 version_id。 |
| 王华川 | 按[行程创建与输入确认](#行程创建与输入确认)、[预算接口与完整样例](#预算接口与完整样例)、[日程校验与住宿记录](#日程校验与住宿记录)制作表单和模拟响应，补齐前端类型；实现版本读取接口。 | 同一页面能从模拟切到真实接口，展示预算、住宿校验、证据和失败原因。 |
| 谢智行 | 协调交接时间与阻塞，按[错误格式与首轮验收](#错误格式与首轮验收)组织演示。 | 对照接口响应、页面和测试结果记录通过项、整改人与复验时间。 |

## HTTP 与数据格式

路径以 `/api/v1` 开头，探活单独使用 `GET /health`。开发默认地址为 `http://127.0.0.1:8000`；本地前端使用 Vite 已配置的 `/api` 代理。JSON 采用 UTF-8 和 snake_case。本文类型中 `?` 表示字段可省略，`| null` 表示允许显式传空。

所有 `/trips` 路由必须携带 `X-Session-Id`（浏览器生成的 UUID）。演示固定会话为 `00000000-0000-4000-8000-000000000001`。三个纯计算路由无需会话。客户端成功时读 JSON，错误时保留 HTTP 状态和结构化错误体（见[错误格式与首轮验收](#错误格式与首轮验收)）。

金额和汇率用十进制字符串，数量与分钟数用整数。时间戳写为 UTC ISO 8601（`Z`），当地日期用 `YYYY-MM-DD`，时区用 IANA 名称。服务端生成的行程、输入版本、运行与方案版本 ID 均为 UUID，样例中的 ID 只用于模拟。

沿用仓库的路由、计算字段、状态枚举和样例数值。[孙、唐、王之间如何交接版本](#孙唐王之间如何交接版本)固定模块间读写接口，[独立开工与首次真实联调](#独立开工与首次真实联调)给出各人独立开工与切换联调的步骤。版本接受、导出和模拟回执按后续里程碑实施。

## 联调时钟和运行限额

东京样例固定在 `2026-11-16T00:00:00Z` 观测和校验。交通、住宿的证据有效期为 30 分钟，路线、天气为 60 分钟，汇率为 24 小时。`now > expires_at` 时过期。单次运行上限为 12 次调用、4 次模型调用、2 次修复、90 秒和 0.10 USD。

## 行程创建与输入确认

孙琮贺实现，王华川调用。确认后才保存输入版本，供唐读取。路径前缀为 `/api/v1`。

### POST /trips　创建草稿，成功返回 201

```json
{"raw_goal":"Three days in Tokyo for business, CNY 5000."}
```

请求至少含非空 `raw_goal` 或 `draft`（下表字段子集），同名值以 `draft` 为准。响应含 `trip_id`、`draft`、`missing_fields`。缺失或歧义的必填值置 `null`，并返回对应字段名。

| draft 字段 | JSON 类型 | 确认时的规则 |
|---|---|---|
| `origin`, `destination` | `string \| null` | 出发地与目的地均必填；每次只支持一个目的地。 |
| `start_date`, `end_date` | `date \| null` | 当地日期，首尾均计入，范围 1～7 天。 |
| `timezone`, `currency` | `string \| null` | 东京为 `Asia/Tokyo`；演示币种为 `CNY` 或 `JPY`。 |
| `budget_amount` | `decimal string \| null` | 非负；换算前保留原币。 |
| `fixed_events`, `preferences` | `FixedEvent[]`, `string[]` | 默认 `[]`。`FixedEvent` 含 `id`、`title`、`start_utc`、`end_utc`、`tz`、`locked`；`location` 可为 `null`，`locked` 恒为 `true`。 |

### 创建响应示例

```json
{
  "trip_id":"00000000-0000-4000-8000-000000000010",
  "draft":{"origin":null,"destination":"Tokyo","start_date":null,
   "end_date":null,"timezone":"Asia/Tokyo","budget_amount":"5000.00",
   "currency":"CNY","fixed_events":[],"preferences":[]},
  "missing_fields":["origin","start_date","end_date"]
}
```

### POST /trips/{trip_id}/inputs/confirm　确认并保存，成功返回 200

```json
{"origin":"Shanghai","destination":"Tokyo","start_date":"2026-11-16",
 "end_date":"2026-11-18","timezone":"Asia/Tokyo","budget_amount":"5000.00",
 "currency":"CNY","preferences":["public transit"],"fixed_events":[
 {"id":"E-01","title":"Meeting","start_utc":"2026-11-17T01:00:00Z",
  "end_utc":"2026-11-17T02:00:00Z","tz":"Asia/Tokyo",
  "location":"Tokyo office","locked":true}]}
```

```json
{"trip_id":"00000000-0000-4000-8000-000000000010",
 "input_version_id":"00000000-0000-4000-8000-000000000020",
 "version_num":1,"status":"confirmed"}
```

确认时直接传表中字段。非法输入返回 `400 INVALID_INPUT`；成功确认保留旧版并生成新版。

## 东京数据从夹具到计算的映射

孙琮贺提供候选和来源元数据，唐独彪将候选转换为预算行、日程条目与住宿记录。王华川用版本响应展示同一份证据，前端无需读取原始夹具。东京样例与证据结构参见 [`tokyo.json`](../backend/app/adapters/fixtures/tokyo.json) 与上文 `Meta` 证据元数据。

### 孙交给唐的最小数据集

```typescript
type Meta = {source_id:string; observed_at:string; expires_at:string;
             mode:"MOCK"};
type Transport = Meta & {price:string|null; currency:string;
  depart_utc:string|null; arrive_utc:string|null};
type Lodging = Meta & {price_per_night:string; nights:number; total:string;
  currency:string; commute_to_office_min:number; local_transport_total:string};
type Route = Meta & {from:string; to:string; duration_min:number};
type Fx = Meta & {from:string; to:string; rate:string};
type DemoOptions = {transport:Transport[]; lodging:Lodging[];
                    routes:Route[]; fx_rates:Fx[];
  budget_defaults:Record<"meals"|"contingency",{amount:string;currency:string}>};
```

交接入口为 `backend/app/adapters/travel_adapter.py` 中的 `load_demo_options(origin, destination, start_date, end_date, timezone) → DemoOptions`。由孙汇集各适配器结果，唐在进程内调用。`GET /api/v1/trips/{trip_id}/options` 对已确认输入返回 200 和同一个 `DemoOptions` 对象。五个入参均为字符串。四个数组键及 `budget_defaults` 均必返；无候选返回 `[]`。交通、住宿和路线每类最多 3 项。

| 费用行 | 读取来源 | 传给计算的数值与 ID |
|---|---|---|
| transport | `T-12.price` | `1800.00`，`evidence_id = T-12` |
| lodging | `H-07.total`（两晚合计） | `1800.00 × 1`；已经含两晚，不再乘 2。 |
| local | `H-07.local_transport_total` | `300.00`；沿用测试的 `R-09`。金额来自酒店夹具，`R-09` 提供对应路线与耗时。 |
| meals / contingency | `budget_defaults` 中的两项 | `600.00` / `300.00`；ID 为 `MEALS` / `CONT`。这两项是显式预算估算，在 `assumptions` 说明。 |

### 孙返回的住宿候选示例

```json
{"source_id":"H-07","observed_at":"2026-11-16T00:00:00Z",
 "expires_at":"2026-11-16T00:30:00Z","mode":"MOCK","price_per_night":"900.00",
 "nights":2,"total":"1800.00","currency":"CNY","commute_to_office_min":45,
 "local_transport_total":"300.00"}
```

T-12 按演示行程首日上海 12:30 起飞、东京 16:30 到达转换为 `04:30Z`、`07:30Z`；孙在夹具中补结构化时刻。未知时刻返回 `null`，唐跳过依赖该时刻的候选。CNY→CNY 在报告与版本证据中统一用 `FX-BASE`；原始 `FX-01` 和币对保留在 payload。

## 预算接口与完整样例

`POST /api/v1/calculation/budget`　由唐独彪实现。下列请求与成功响应配套，覆盖东京样例的全部五笔费用。王华川可直接复制为前端模拟数据。

### 请求

```json
{
  "base_currency":"CNY", "confirmed_budget":"5000.00",
  "lines":[
    {"item_id":"t","category":"transport","quantity":1,
     "unit_price":"1800.00","currency":"CNY","evidence_id":"T-12"},
    {"item_id":"h","category":"lodging","quantity":1,
     "unit_price":"1800.00","currency":"CNY","evidence_id":"H-07"},
    {"item_id":"l","category":"local","quantity":1,
     "unit_price":"300.00","currency":"CNY","evidence_id":"R-09"},
    {"item_id":"m","category":"meals","quantity":1,
     "unit_price":"600.00","currency":"CNY","evidence_id":"MEALS"},
    {"item_id":"c","category":"contingency","quantity":1,
     "unit_price":"300.00","currency":"CNY","evidence_id":"CONT"}
  ],
  "fx_rates":{
    "CNY":{"rate":"1.0","evidence_id":"FX-BASE",
           "observed_at":"2026-11-16T00:00:00Z"},
    "JPY":{"rate":"0.048","evidence_id":"FX-01",
           "observed_at":"2026-11-16T00:00:00Z"}
  }
}
```

### HTTP 200　成功响应

```json
{"status":"pass","error_code":null,"base_currency":"CNY",
 "line_totals":[{"item_id":"t","amount_base":"1800.00"},
   {"item_id":"h","amount_base":"1800.00"},{"item_id":"l","amount_base":"300.00"},
   {"item_id":"m","amount_base":"600.00"},{"item_id":"c","amount_base":"300.00"}],
 "category_totals":{"transport":"1800.00","lodging":"1800.00","local":"300.00",
   "meals":"600.00","contingency":"300.00"},"grand_total":"4800.00","headroom":"200.00"}
```

### HTTP 200　删除 fx_rates.CNY 后的响应

```json
{"status":"unknown","error_code":"UNKNOWN_FX","base_currency":"CNY",
 "line_totals":[],"category_totals":{},"grand_total":null,"headroom":null}
```

四个顶层键必填；`fx_rates` 按实际币种给值。`quantity` 为非负整数，逐行换算后按基础币种最小单位舍入再求和。超预算返回 `fail / OVER_BUDGET` 并保留负余量。缺汇率时页面显示 `Budget unavailable: missing exchange rate.`

## 日程校验与住宿记录

`POST /api/v1/calculation/schedule`　唐独彪在服务端组装并校验，王华川在版本页读取校验结果。单独调试此计算接口时，前端与后端使用相同的请求类型。

### 可复制请求：两晚住宿与一场固定会议

```json
{
 "start_date":"2026-11-16","end_date":"2026-11-18","timezone":"Asia/Tokyo",
 "items":[{"item_id":"E-01","start_utc":"2026-11-17T01:00:00Z",
   "end_utc":"2026-11-17T02:00:00Z","tz":"Asia/Tokyo",
   "location":"Tokyo office","locked":true}],
 "routes":[],"buffer_min":15,
 "required_overnight_dates":["2026-11-16","2026-11-17"],
 "lodging_stays":[
   {"stay_id":"H-07@2026-11-16","date":"2026-11-16","evidence_id":"H-07"},
   {"stay_id":"H-07@2026-11-17","date":"2026-11-17","evidence_id":"H-07"}]
}
```

| 字段 | 定义与边界 |
|---|---|
| 日期、时区、items | 必填。`items` 是按开始时间排序的数组，`item_id` 在请求内唯一。每项必含 `item_id`、`start_utc`、`end_utc`、`tz`；`location` 默认为 `null`，`locked` 默认为 `false`。固定会议锁定。 |
| routes, buffer_min | `routes` 默认 `[]`。每条含 `from_item_id`、`to_item_id`、`duration_min`（非负整数）、`evidence_id`。`buffer_min` 默认 15 分钟。 |
| 住宿输入 | `required_overnight_dates` 与 `lodging_stays` 默认 `[]`。东京按当地日期从入住日逐夜列到离店前一晚。每条 `stay_id` = 来源 ID + `@` + 当地日期。王在前端 `CheckScheduleRequest` 补上 `lodging_stays?: LodgingStay[]`。 |

### 判定结果

响应始终含 `status`、`error_code`、`rule_results`。`RuleResult` 必含 `rule_id`、`status`、`affected_item_ids` 和 `message`；无说明时 `message` 为 `null`。多个规则取 `fail` 优先于 `unknown`，最后是 `pass`。对上例，住宿规则返回 `pass`，整体 `status` 为 `pass`，`error_code` 为 `null`。

若只删除 11 月 17 日的住宿记录，总状态为 `fail`，该规则条目如下。`affected_item_ids` 放实际缺失夜的稳定标识，前端可据此定位日期。

```json
{"rule_id":"BR-04.overnight","status":"fail",
 "affected_item_ids":["overnight:2026-11-17"],
 "message":"Missing lodging for 2026-11-17."}
```

此例 `rule_results` 可以同时含其他通过项。缺夜属于已知的约束失败，整体 `error_code` 为 `null`。相邻条目若缺路线耗时则返回 `unknown / INCOMPLETE_EVIDENCE`；已知时间不足则 `BR-03.transfer` 返回 `fail`。

## 综合校验与候选版本数据

`POST /api/v1/calculation/validate`　由唐独彪实现。预算、日程与证据合成同一份报告；王华川从报告读取金额、警告与逐条结果。

### 计算请求与响应

```typescript
type ValidateRequest = {budget:CalculateBudgetRequest;
  schedule:CheckScheduleRequest; evidence?:EvidenceFreshness[]};
type EvidenceFreshness = {evidence_id:string; observed_at:string;
  category:"transport"|"lodging"|"route"|"weather"|"fx"|"calendar"};
type Report = {status:"Valid against evidence"|"Invalid"|"Needs attention";
  reasons:string[]; assumptions:string[]; input_hash:string;
  budget:CalculateBudgetResponse|null; schedule:CheckScheduleResponse|null};
```

`budget`、`schedule` 分别使用[预算接口与完整样例](#预算接口与完整样例)、[日程校验与住宿记录](#日程校验与住宿记录)的完整请求。`evidence` 默认 `[]`，每个使用的外部来源须有匹配记录。东京样例使用 `T-12`、`H-07`、`R-09`、`FX-BASE`，时间均取夹具基准。`MEALS` 和 `CONT` 列入 `assumptions`；固定会议按用户确认输入读取。

规则有 `fail` 时总体为 `Invalid`；其余情况下有 `unknown`、缺证据或过期则为 `Needs attention`；全部通过为 `Valid against evidence`。`reasons` 与 `assumptions` 无项时返回 `[]`。本轮正常完成综合校验时返回两个子报告。王在 `smarttrip.ts` 中给 `ValidateItineraryResponse` 补齐 `budget`、`schedule`；`Report` 为该响应的别名。

### input_hash 的生成（本版固定）

唐在服务端补全模型默认值，保留数组顺序，递归按对象键名排序，取紧凑 UTF-8 JSON 的 SHA-256 小写十六进制。相同请求与默认值产生相同哈希。前端按普通字符串传递。

```python
import hashlib, json
payload = request.model_dump(mode="json", exclude_none=False)
raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
input_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()
```

### GET /trips/{trip_id}/versions/{version_id}　200

以下业务路径省略 `/api/v1`。唐生成并保存候选及其校验报告，孙提供持久层，王实现读取路由。版本只可在所属行程与会话内读取。响应如下，数组可以为空。

```typescript
type Version = {trip_id:string; version_id:string; input_version_id:string;
  version_num:number; state:"Candidate"|"Accepted"|"Rejected"|"Historical";
  validation:Report; items:VersionItem[]; evidence:Source[]};
type VersionItem = {item_id:string; title:string; start_utc:string;
  end_utc:string; tz:string; locked:boolean; evidence_ids:string[]};
type Source = Meta & {category:EvidenceFreshness["category"];
  payload:Record<string,unknown>};
```

`Source.payload` 为[东京数据从夹具到计算的映射](#东京数据从夹具到计算的映射)对应夹具条目的原始字段。页面按 `evidence_ids` 匹配 `Source.source_id`；固定会议的 `evidence_ids` 可为空。持久层版本 id 对外命名为 `version_id`，`validation` 映射已存的 `validation_report_json`。

## 启动、轮询与前端调用

唐独彪实现生成、轮询和停止，王华川用返回的 `run_id` 轮询，再用 `version_id` 打开结果页。生成只创建候选；此前已接受版本保留。

| 方法与路径（相对 `/api/v1/trips/{trip_id}`） | 成功 | 请求和状态转换 |
|---|---|---|
| `POST /runs/generate` | `202 Run` | 请求仅含 `input_version_id`，必须是当前确认版本。返回 `Queued`，新运行只调度一次。 |
| `GET /runs/{run_id}` | `200 Run` | 无请求体。前端每秒查询一次；除 `Queued`、`Running` 外均为终态。 |
| `POST /runs/{run_id}/stop` | `200 Run` | 空请求体。进行中转为 `Canceled`，2 秒内停止新调度并忽略迟到结果；终态重复停止返回原状态。 |

### Run 的固定响应形状

```json
{"run_id":"00000000-0000-4000-8000-000000000030",
 "trip_id":"00000000-0000-4000-8000-000000000010",
 "input_version_id":"00000000-0000-4000-8000-000000000020",
 "status":"Queued","planner_mode":"deterministic_demo","version_id":null,
 "external_calls_count":0,"model_calls_count":0,"repair_attempts":0,
 "estimated_cost_usd":"0.00","failure_reason":null}
```

所有键必返。前三个 ID 为 UUID 字符串；计数为非负整数；成本为十进制字符串。`status` 可取 `Queued`、`Running`、`Completed`、`Needs attention`、`Failed`、`Canceled`。首次联调固定 `deterministic_demo`。`Completed` 必有 `version_id`；`Needs attention` 如已保存可审阅草案也返回 `version_id`，其余情形为 `null`。`failure_reason` 在异常或需关注时为英文说明，其余为 `null`。

### 页面调用示例（TypeScript）

```typescript
const root = `/api/v1/trips/${tripId}`;
const created = await api<Run>(`${root}/runs/generate`, {
  method: "POST", body: JSON.stringify({input_version_id: inputVersionId})
});
let run = created;
while (run.status === "Queued" || run.status === "Running") {
  await new Promise(resolve => setTimeout(resolve, 1000));
  run = await api<Run>(`${root}/runs/${run.run_id}`);
}
if (run.version_id) {
  const v = await api<Version>(`${root}/versions/${run.version_id}`);
  // Render v.items, v.validation and v.evidence.
}
```

## 错误格式与首轮验收

成功响应统一使用前述对象。因金额或行程约束得到的 `pass`、`fail`、`unknown` 以 HTTP 200 返回；无法接受请求本身时返回下列 HTTP 错误。

### 统一错误体

```json
{"error":{"code":"INVALID_INPUT","message":"End date precedes start date.",
          "field":"end_date"}}
```

`code` 与 `message` 为必填字符串；`field` 始终返回，无法定位单一字段时为 `null`。孙在 FastAPI 统一异常处理，模型校验错误同样返回此格式；王在 `client.ts` 中读取 `error.code`、`error.message`。

| HTTP | error.code | 何时返回 |
|---|---|---|
| 400 | `INVALID_INPUT` | 字段缺失、格式不合法或输入范围错误。 |
| 401 | `SESSION_REQUIRED` | 行程路由缺少有效的 `X-Session-Id`。 |
| 404 | `NOT_FOUND` | 行程／运行／版本不存在或不属于当前会话。 |
| 409 | `INPUT_NOT_CONFIRMED`、`INPUT_VERSION_CONFLICT`、`RUN_ACTIVE` | 未确认就启动、启动时输入版本已替换、同一行程已有活跃运行时，分别返回左列对应错误码。 |

### 验收时使用相同的输入和断言

| 场景 | 动作 | 可观察的预期结果 |
|---|---|---|
| 草稿与确认 | 创建后缺 origin 和日期；补齐并确认，再换会话读取版本。 | 缺失字段数组有对应键；确认返回输入版本；跨会话读取统一 404。 |
| 预算与错误 | 先送五笔费用，再删除 `fx_rates.CNY`。 | 第一次总额 4800.00、余量 200.00；第二次 `unknown / UNKNOWN_FX`，两个金额为 null。 |
| 住宿覆盖 | 先传 16、17 日两晚，再删去 17 日住宿。 | `BR-04.overnight` 从 pass 变 fail，页面可定位 `overnight:2026-11-17`。 |
| 时间冲突 | 东京当地 09:40 到达、10:00 会议，换乘 45 分钟、缓冲 15 分钟。 | 日程结果为 fail；失败规则 `BR-03.transfer` 指向受影响条目。 |
| 运行与查看 | 启动并轮询至 Completed，打开返回的版本 ID；重复校验同一输入。 | 版本为 Candidate，展示预算、时间轴与证据；两次 `input_hash` 相同。 |

谢智行依据实际响应、测试结果和页面演示记录验收。三名开发负责人分别修复自己模块的问题。以上为实现目标；当前仓库中的占位和跳过用例仍需实现并验证。

## 孙、唐、王之间如何交接版本

孙琮贺在 `backend/app/db/repository.py` 提供以下同步函数。唐和王可以用返回相同对象的内存替身开发和测试；接库时保持调用方式与返回字段一致。

### 三处共享调用

```text
get_confirmed_input(db, session_id, trip_id, input_version_id) -> ConfirmedInput
finish_candidate(db, session_id, trip_id, run_id, draft) -> Run
get_version(db, session_id, trip_id, version_id) -> Version
```

| 提供／调用 | 输入和返回对象 | 实现时必须一致 |
|---|---|---|
| 孙提供，唐读取 | `ConfirmedInput` = [行程创建与输入确认](#行程创建与输入确认)的确认请求字段，加 `trip_id`、`input_version_id`、`version_num`、`status`。 | `db` 是 SQLAlchemy Session。跨会话统一 404；尚无确认版本或请求的版本已替换，按[错误格式与首轮验收](#错误格式与首轮验收)返回 409。 |
| 孙提供，唐调用 | `draft` 含[综合校验与候选版本数据](#综合校验与候选版本数据)的 `items`、`validation`、`evidence`。唐将三者一次性交给 `finish_candidate`。 | 孙分配 `version_id` 和行程内递增的 `version_num`。一个事务保存候选、该版本的证据快照和运行状态。已取消则返回 `Canceled`；重复完成同一 run 返回原结果。 |
| 孙提供，王调用 | `get_version` 返回[综合校验与候选版本数据](#综合校验与候选版本数据)的完整 `Version`。按 `trip_id` 和 `version_id` 读取该版本当时的快照。 | `items_json` 保留各项的 `evidence_ids`。版本表增设 `evidence_snapshot_ids_json` 指向本版快照；按这些 ID 读回证据。`run_id` 在候选版本上唯一。 |

以上 ID 和 `session_id` 均为字符串。成功保存有效报告时运行状态为 `Completed`；报告为 `Invalid` 或 `Needs attention` 且保留候选时，运行状态为 `Needs attention`，返回可审阅的 `version_id`。生成从不自动切换已接受版本。

### 谁负责调整共享文件

孙负责 `main.py` 的路由挂载和数据库模型。唐在 `api/planning.py` 提供 `/options`、生成、轮询和停止路由，在 `api/calculation.py` 提供三个计算路由；王在 `api/versions.py` 提供版本读取并维护前端类型。各人只向孙交付本模块的 router。

补齐缺价约定：唐把 `BudgetLine.unit_price` 定义为必传的 `str | None`，王同步为 `string | null`。显式 `null` 返回 HTTP 200、`unknown / MISSING_PRICE`，空明细和金额与[预算接口与完整样例](#预算接口与完整样例)缺汇率响应相同；漏传此键或传非法金额字符串均返回 HTTP 400 / `INVALID_INPUT`。

## 独立开工与首次真实联调

孙先做数据与行程，唐用固定输入做计算，王用模拟响应做页面。三个分支先分别验收，再依次接真实接口。

### 王华川可直接并入 smarttrip.ts 的类型

```typescript
export type LodgingStay = {stay_id:string; date:string; evidence_id:string};
export type Run = {
  run_id:string; trip_id:string; input_version_id:string;
  status:"Queued"|"Running"|"Completed"|"Needs attention"|"Failed"|"Canceled";
  planner_mode:"deterministic_demo"|"llm_react"; version_id:string|null;
  external_calls_count:number; model_calls_count:number; repair_attempts:number;
  estimated_cost_usd:string; failure_reason:string|null;
};
```

同时按[日程校验与住宿记录](#日程校验与住宿记录)扩展 `CheckScheduleRequest`，按[综合校验与候选版本数据](#综合校验与候选版本数据)扩展 `ValidateItineraryResponse`。页面依赖一个可替换的请求函数：开发时依次返回[启动、轮询与前端调用](#启动轮询与前端调用)的 Queued 样例、带 `version_id` 的 Completed 样例、[综合校验与候选版本数据](#综合校验与候选版本数据)的 `Version`；接通时换回 `api<T>`。

### 每个人的第一个独立验收

| 负责人 | 不等其他成员就能做 | 切到真实接口的条件 |
|---|---|---|
| 孙琮贺 | 用[行程创建与输入确认](#行程创建与输入确认)创建并确认行程；直接调用 `load_demo_options`，检查 H-07、两个默认费用项和证据时间。 | 用同一 `X-Session-Id` 走通创建和确认，把返回的两个真实 ID 交给唐、王。 |
| 唐独彪 | 用[预算接口与完整样例](#预算接口与完整样例)的预算和[日程校验与住宿记录](#日程校验与住宿记录)的日程直接调用计算函数。覆盖四条原有契约测试，再演示单独移除一晚。 | 孙挂载计算路由后，向预算接口发送[预算接口与完整样例](#预算接口与完整样例)的 JSON。五笔费用合计 4800.00，缺汇率时金额为 null。 |
| 王华川 | 用同一响应对象先显示 4800.00 和 200.00，再换缺汇率响应和缺夜规则。模拟结果页保留固定会议。 | 在浏览器请求 `/api/v1/...`，确认 Vite 转发至后端；对照 HTTP 响应、页面金额和缺失日期。 |

### 谢智行组织的第一次集成演示

两端各开一个终端：`backend` 下运行 `python -m uvicorn app.main:app --reload`，`frontend` 下运行 `pnpm run dev`。先访问后端 `/health`，再用 `/openapi.json` 检查本次要联调的路由已挂载。环境与依赖按 `CONTRIBUTING.md` 安装。

孙创建并确认 → 唐生成候选 → 王用版本 ID 读回并展示；随后复跑[错误格式与首轮验收](#错误格式与首轮验收)的异常用例。预算或页面用模拟数据通过，只记作模块通过；到真实接口和页面都符合预期时，再记作联调通过。
