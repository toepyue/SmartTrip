// Lightweight event bridge for truly proactive SmartTrip Agent prompts.
import type { TripDraft } from '../types/smarttrip'

export const OPEN_AGENT_EVENT = 'smarttrip-open-agent'
export const APPLY_DRAFT_EVENT = 'smarttrip-apply-agent-draft'
export const DEFER_TO_FORM_EVENT = 'smarttrip-defer-to-form'

export interface OpenAgentDetail {
  tripId?: string | null
  versionId?: string | null
  initialDraft?: Partial<TripDraft> | null
  initialMessage?: string | null
  language?: 'zh' | 'en'
  modelConsent?: boolean
  mode?: 'collect_missing' | 'resolve_conflict'
  firstMissingField?: string | null
}

export function openProactiveAgent(detail: OpenAgentDetail = {}) {
  window.dispatchEvent(new CustomEvent<OpenAgentDetail>(OPEN_AGENT_EVENT, { detail }))
}

export function dispatchApplyAgentDraft(draft: TripDraft) {
  window.dispatchEvent(new CustomEvent<TripDraft>(APPLY_DRAFT_EVENT, { detail: draft }))
}

export function dispatchDeferToForm(field?: string | null) {
  window.dispatchEvent(new CustomEvent<string | null>(DEFER_TO_FORM_EVENT, { detail: field ?? null }))
}
