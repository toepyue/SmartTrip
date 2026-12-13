// 行程录入相关接口。孙琮贺 的真实接口合并到 main 之前，默认使用模拟响应（M1）。
// 切换到真实接口：在 frontend/.env.local 写入 VITE_USE_MOCK=false 后重启 pnpm run dev。
import { api } from './client'
import { mockConfirmTrip, mockCreateTrip, mockSetConsent } from './mockTrips'
import type {
  ConfirmTripRequest, ConfirmTripResponse, ConsentRequest, CreateTripRequest, CreateTripResponse,
} from '../types/smarttrip'

export const USE_MOCK = import.meta.env.VITE_USE_MOCK !== 'false'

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
