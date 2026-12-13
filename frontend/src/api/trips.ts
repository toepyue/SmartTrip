// Online and local development use the backend; set VITE_USE_MOCK=true for frontend-only demos.
import { api } from './client'
import { mockConfirmTrip, mockCreateTrip, mockSetConsent } from './mockTrips'
import type {
  ConfirmTripRequest, ConfirmTripResponse, ConsentRequest, CreateTripRequest, CreateTripResponse,
} from '../types/smarttrip'

export const USE_MOCK = import.meta.env.VITE_USE_MOCK === 'true'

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
