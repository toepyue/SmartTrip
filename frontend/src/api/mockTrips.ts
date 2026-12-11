// M1 模拟响应：形状与 docs/examples/tokyo-first-round.json 的 create_response / confirm_response 一致。
import { ApiError } from './client'
import type { ConfirmTripRequest, ConfirmTripResponse, CreateTripRequest, CreateTripResponse, TripDraft } from '../types/smarttrip'

const DEMO_TRIP_ID = '00000000-0000-4000-8000-000000000010'
const REQUIRED = ['origin', 'destination', 'start_date', 'end_date', 'timezone', 'budget_amount', 'currency'] as const
let versionNum = 0

const wait = () => new Promise(resolve => setTimeout(resolve, 400))

// 只识别演示例子（东京、上海、单一金额、两个日期），和后端的保守提取一致：认不出就留空
function extract(goal: string): Partial<TripDraft> {
  const fields: Partial<TripDraft> = {}
  if (/\b(?:to|in|visit)\s+tokyo\b|^\s*tokyo\b/i.test(goal)) Object.assign(fields, { destination: 'Tokyo', timezone: 'Asia/Tokyo' })
  if (/\bfrom\s+shanghai\b|\bshanghai\s+(?:to\b|→)/i.test(goal)) fields.origin = 'Shanghai'
  const amounts = [...goal.matchAll(/\b(CNY|JPY)\s*([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(\.[0-9]+)?/gi)]
  if (amounts.length === 1) {
    const [, cur, whole, frac] = amounts[0]
    fields.currency = cur.toUpperCase() as 'CNY' | 'JPY'
    fields.budget_amount = whole.replace(/,/g, '') + '.' + (frac ?? '.').slice(1).padEnd(2, '0')
  }
  const dates = goal.match(/\b\d{4}-\d{2}-\d{2}\b/g)
  if (dates?.length === 2) Object.assign(fields, { start_date: dates[0], end_date: dates[1] })
  return fields
}

export async function mockCreateTrip(body: CreateTripRequest): Promise<CreateTripResponse> {
  await wait()
  const goal = (body.raw_goal ?? '').trim()
  if (!goal && !body.draft) throw new ApiError(400, 'Provide a travel goal or draft fields.', 'INVALID_INPUT', 'raw_goal')
  const draft: TripDraft = {
    origin: null, destination: null, start_date: null, end_date: null, timezone: null,
    budget_amount: null, currency: null, fixed_events: [], preferences: [],
    ...extract(goal), ...body.draft,
  }
  return { trip_id: DEMO_TRIP_ID, draft, missing_fields: REQUIRED.filter(k => draft[k] == null) }
}

export async function mockConfirmTrip(tripId: string, _body: ConfirmTripRequest): Promise<ConfirmTripResponse> {
  await wait()
  versionNum += 1
  return {
    trip_id: tripId,
    input_version_id: `00000000-0000-4000-8000-${String(20 + versionNum - 1).padStart(12, '0')}`,
    version_num: versionNum,
    status: 'confirmed',
  }
}

export async function mockSetConsent(): Promise<unknown> {
  await wait()
  return {}
}
