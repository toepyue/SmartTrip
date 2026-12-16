// 行程录入相关接口。孙琮贺 的真实接口合并到 main 之前，默认使用模拟响应（M1）。
// 切换到真实接口：在 frontend/.env.local 写入 VITE_USE_MOCK=false 后重启 pnpm run dev。
import { api } from './client'
import { mockConfirmTrip, mockCreateTrip, mockSetConsent } from './mockTrips'
import type {
  ConfirmTripRequest, ConfirmTripResponse, ConsentRequest, CreateTripRequest, CreateTripResponse,
  ExtractGoalResponse, SystemMode,
} from '../types/smarttrip'

export const USE_MOCK = import.meta.env.VITE_USE_MOCK !== 'false'

const DEFAULT_CURRENCIES: SystemMode['supported_currencies'] = ['CNY', 'USD', 'EUR', 'GBP', 'JPY', 'HKD', 'SGD']

export function getSystemMode(): Promise<SystemMode> {
  if (USE_MOCK) return Promise.resolve({ data_mode: 'MOCK', llm_enabled: false, supported_currencies: DEFAULT_CURRENCIES })
  return api('/api/v1/system/mode')
}

export async function extractGoal(rawGoal: string, useLlm = true): Promise<ExtractGoalResponse> {
  if (USE_MOCK) {
    const created = await mockCreateTrip({ raw_goal: rawGoal })
    return { draft: created.draft, missing_fields: created.missing_fields, extractor: 'rule_fallback', warnings: [] }
  }
  return api('/api/v1/trips/extract', { method: 'POST', body: JSON.stringify({ raw_goal: rawGoal, use_llm: useLlm }) })
}

export function createTrip(body: CreateTripRequest): Promise<CreateTripResponse> {
  if (USE_MOCK) return mockCreateTrip(body)
  return api('/api/v1/trips', { method: 'POST', body: JSON.stringify(body) })
}

export function confirmTrip(tripId: string, body: ConfirmTripRequest): Promise<ConfirmTripResponse> {
  if (USE_MOCK) return mockConfirmTrip(tripId, body)
  return api(`/api/v1/trips/${encodeURIComponent(tripId)}/inputs/confirm`, { method: 'POST', body: JSON.stringify(body) })
}

export function setConsent(tripId: string, body: ConsentRequest): Promise<unknown> {
  if (USE_MOCK) return mockSetConsent()
  return api(`/api/v1/trips/${encodeURIComponent(tripId)}/consent`, { method: 'POST', body: JSON.stringify(body) })
}
