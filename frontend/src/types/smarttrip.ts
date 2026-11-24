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
  unit_price: string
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
  confirmed_budget: string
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
  input_hash: string
}
