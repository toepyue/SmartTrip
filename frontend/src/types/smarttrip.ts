// 与 backend/app/calculation/schemas.py 对齐的共享类型（契约文件，改动需同步）。

export type RuleStatus = 'pass' | 'fail' | 'unknown'

export type OverallStatus =
  | 'Valid against evidence'
  | 'Invalid'
  | 'Needs attention'

export interface BudgetLine {
  item_id: string
  category: string
  quantity: number
  unit_price: string | null // 显式 null = 缺价，返回 unknown / MISSING_PRICE
  currency: string
  evidence_id: string
}

export interface FxRate {
  rate: string
  evidence_id: string
  observed_at: string
}

export interface CalculateBudgetRequest {
  base_currency: string
  confirmed_budget: string | null
  lines: BudgetLine[]
  fx_rates: Record<string, FxRate>
}

export interface CalculateBudgetResponse {
  status: RuleStatus
  error_code: string | null
  base_currency: string
  line_totals: { item_id: string; amount_base: string }[]
  category_totals: Record<string, string>
  grand_total: string | null
  headroom: string | null
}

export interface TimedItem {
  item_id: string
  start_utc: string
  end_utc: string
  tz: string
  location?: string | null
  locked?: boolean
}

export interface CheckScheduleRequest {
  start_date: string
  end_date: string
  timezone: string
  items: TimedItem[]
  routes: { from_item_id: string; to_item_id: string; duration_min: number; evidence_id: string }[]
  buffer_min?: number
  required_overnight_dates?: string[]
  lodging_stays?: LodgingStay[]
}

export interface LodgingStay {
  stay_id: string // 来源 ID + '@' + 当地日期，如 "H-07@2026-11-16"
  date: string
  evidence_id: string
}

export interface CheckScheduleResponse {
  status: RuleStatus
  error_code: string | null
  rule_results: { rule_id: string; status: RuleStatus; affected_item_ids: string[]; message?: string | null }[]
}

export interface ValidateItineraryResponse {
  status: OverallStatus
  reasons: string[]
  assumptions: string[]
  ai_assisted?: boolean
  day_ideas?: { day: string; activity: string }[]
  input_hash: string
  budget: CalculateBudgetResponse | null
  schedule: CheckScheduleResponse | null
}

// docs/09 中称为 Report，与上面是同一个对象
export type Report = ValidateItineraryResponse

// ---- 行程录入（UI-01），对齐 孙琮贺 backend/app/api/trip_inputs.py 与 docs/09 “行程创建与输入确认” ----

export type Currency = 'CNY' | 'USD' | 'EUR' | 'GBP' | 'JPY' | 'HKD' | 'SGD'

export interface SystemMode {
  data_mode: 'LIVE' | 'MOCK'
  llm_enabled: boolean
  supported_currencies: Currency[]
}

export interface FixedEvent {
  id: string
  title: string
  start_utc: string // ISO 8601 UTC，如 "2026-11-17T01:00:00Z"
  end_utc: string
  tz: string // IANA 时区，如 "Asia/Tokyo"
  location?: string | null
  locked: true
}

export interface TripDraft {
  origin: string | null
  destination: string | null
  start_date: string | null // YYYY-MM-DD，当地日期
  end_date: string | null
  timezone: string | null
  budget_amount: string | null // 十进制字符串，如 "5000.00"
  currency: Currency | null
  fixed_events: FixedEvent[]
  preferences: string[]
}

export interface TripSummary {
  id: string
  title: string
}

export interface TripListItem extends TripSummary {
  start_date: string | null
  end_date: string | null
}

export interface RenameTripRequest {
  title: string
}

export interface CreateTripRequest {
  raw_goal?: string | null
  draft?: Partial<TripDraft>
}

export interface CreateTripResponse {
  trip_id: string
  draft: TripDraft
  missing_fields: string[]
}

export interface ExtractGoalResponse {
  draft: TripDraft
  missing_fields: string[]
  extractor: 'llm' | 'rule_fallback'
  warnings: string[]
}

export interface ConfirmTripRequest {
  origin: string
  destination: string
  start_date: string
  end_date: string
  timezone: string
  budget_amount: string
  currency: Currency
  preferences: string[]
  fixed_events: FixedEvent[]
}

export interface VersionInput extends ConfirmTripRequest, ConfirmTripResponse {
  raw_goal: string | null
}

export interface ConfirmTripResponse {
  trip_id: string
  input_version_id: string
  version_num: number
  status: 'confirmed'
}

export interface ConsentRequest {
  calendar_consent?: boolean
  model_consent?: boolean
}

// ---- 规划运行与版本（UI-02），对齐 docs/09 “启动、轮询与前端调用” 与 “综合校验与候选版本数据” ----

export type RunStatus = 'Queued' | 'Running' | 'Completed' | 'Needs attention' | 'Failed' | 'Canceled'

export interface Run {
  run_id: string
  trip_id: string
  input_version_id: string
  status: RunStatus
  planner_mode: string // 首轮固定为 'deterministic_demo'
  version_id: string | null
  external_calls_count: number
  model_calls_count: number
  repair_attempts: number
  estimated_cost_usd: string
  failure_reason: string | null
}

export type EvidenceCategory = 'transport' | 'lodging' | 'route' | 'weather' | 'fx' | 'calendar'

export type VersionItemType = 'flight' | 'lodging' | 'fixed_event' | 'activity' | 'photo_spot' | 'transit'
export type SourceBadge = 'LIVE' | 'MOCK' | 'AI_SUGGESTED' | 'ESTIMATED' | 'USER'

export interface TransitDetails {
  mode: string
  from_label: string
  to_label: string
  departure_local: string
  arrival_local: string
  duration_min: number
  buffer_min?: number
  distance_km?: number | null
  walk_min?: number | null
  lines?: string[]
  boarding_station?: string | null
  alighting_station?: string | null
  transfers?: number | null
  steps?: string[]
  estimated?: boolean
  method?: string | null
}

export interface VersionItem {
  item_id: string
  title: string
  start_utc: string
  end_utc: string
  tz: string
  locked: boolean
  evidence_ids: string[]
  item_type?: VersionItemType
  location?: string | null
  notes?: string | null
  source_badge?: SourceBadge
  transit_details?: TransitDetails | null
}

// ---- Proactive Agent (Slide 5) ----

export interface AgentOption {
  id: string
  icon: string
  label: string
  kind: 'instant' | 'input_budget' | 'input_dates' | 'focus_input' | 'plan' | 'accept'
  suggested_value?: string
  payload?: Record<string, unknown>
}

export interface BudgetBreakdown {
  currency: string
  confirmed_budget: string
  grand_total: string
  over_by: string
  flight_cost: string
  lodging_cost: string
  meals_and_contingency: string
  remaining_for_lodging: string
  nights: number
}

export interface AgentMessage {
  role: 'user' | 'assistant'
  kind: string
  content: string
  validation_status?: OverallStatus
  breakdown?: BudgetBreakdown
  missing_fields?: string[]
  reasons?: string[]
  unmet_notes?: string[]
  warnings?: string[]
  options?: AgentOption[]
  action_id?: string
}

export interface AgentSessionState {
  session_id: string
  trip_id: string | null
  language: 'zh' | 'en'
  stage: 'collecting' | 'ready_to_plan' | 'conflict' | 'review' | 'accepted'
  model_consent: boolean
  draft: TripDraft
  missing_fields: string[]
  messages: AgentMessage[]
  last_version_id: string | null
  latest_version?: Version | null
}

export interface Source {
  source_id: string
  category: EvidenceCategory
  mode: 'MOCK' | string
  observed_at: string
  expires_at: string
  payload: Record<string, unknown>
}

export interface Version {
  trip_id: string
  version_id: string
  base_version_id: string | null
  input_version_id: string
  version_num: number
  state: 'Candidate' | 'Accepted' | 'Rejected' | 'Historical'
  validation: Report
  items: VersionItem[]
  evidence: Source[]
}

export interface VersionSummary {
  version_id: string
  version_num: number
  state: Version['state']
  validation_status: OverallStatus | 'Pending'
  created_at: string
}

export interface VersionList {
  trip_id: string
  current_accepted_version_id: string | null
  versions: VersionSummary[]
}

export interface SimulationReceipt {
  receipt_id: string
  trip_id: string
  version_id: string
  version_num: number
  action_type: 'simulate_hotel_selection' | 'simulate_flight_selection'
  option_source_id: string
  disclosed_amount: string
  currency: string
  actual_charge: string
  mode: 'MOCK'
  external_sharing: 'none'
  acknowledged: boolean
  created_at: string
}
