// Proactive Agent conversational workflow API client (/api/v1/agent/*).
import { api } from './client'
import type { AgentSessionState, TripDraft } from '../types/smarttrip'

export interface CreateAgentSessionInput {
  trip_id?: string | null
  version_id?: string | null
  initial_draft?: Partial<TripDraft> | null
  initial_message?: string | null
  language?: 'zh' | 'en'
  model_consent?: boolean
}

export interface SendAgentMessageInput {
  text?: string
  action_id?: string
  action_payload?: Record<string, unknown>
  model_consent?: boolean
  auto_plan?: boolean
}

export function createAgentSession(body: CreateAgentSessionInput = {}): Promise<AgentSessionState> {
  return api('/api/v1/agent/sessions', {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function getAgentSession(sessionId: string): Promise<AgentSessionState> {
  return api(`/api/v1/agent/sessions/${encodeURIComponent(sessionId)}`)
}

export function sendAgentMessage(
  sessionId: string,
  body: SendAgentMessageInput,
): Promise<AgentSessionState> {
  return api(`/api/v1/agent/sessions/${encodeURIComponent(sessionId)}/message`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
}

export function planAgentSession(
  sessionId: string,
  modelConsent?: boolean,
): Promise<AgentSessionState> {
  return api(`/api/v1/agent/sessions/${encodeURIComponent(sessionId)}/plan`, {
    method: 'POST',
    body: JSON.stringify(modelConsent === undefined ? {} : { model_consent: modelConsent }),
  })
}

export function acceptAgentSession(
  sessionId: string,
  versionId?: string | null,
  idempotencyKey?: string,
): Promise<AgentSessionState> {
  return api(`/api/v1/agent/sessions/${encodeURIComponent(sessionId)}/accept`, {
    method: 'POST',
    body: JSON.stringify({
      version_id: versionId ?? null,
      idempotency_key: idempotencyKey ?? crypto.randomUUID(),
    }),
  })
}
