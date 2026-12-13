// 规划运行与版本读取（docs/09 “启动、轮询与前端调用”）。
// 模拟模式下依次返回 queued_run → terminal_run → version_response（东京三例），与真实接口形状一致。
import { api, ApiError } from './client'
import { USE_MOCK } from './trips'
import cases from './mocks/tokyoCases.json'
import revision from './mocks/tokyoRevision.json'
import type { Run, SimulationReceipt, Version, VersionList } from '../types/smarttrip'

export type MockCase = 'baseline' | 'transfer_conflict' | 'missing_fx'
export const MOCK_CASES: { id: MockCase; label: string }[] = [
  { id: 'baseline', label: 'Normal (total 4,800)' },
  { id: 'transfer_conflict', label: 'Time conflict (arrives 10:40)' },
  { id: 'missing_fx', label: 'Missing exchange rate' },
]

const fixtures = cases as unknown as Record<MockCase, { queued_run: Run; terminal_run: Run; version_response: Version }>
const mockVersions: Version[] = [...Object.values(fixtures).map(c => c.version_response), revision as unknown as Version]
const root = (tripId: string) => `/api/v1/trips/${encodeURIComponent(tripId)}`
const wait = (ms: number) => new Promise(resolve => setTimeout(resolve, ms))
const mockBaseVersion = new Map<string, Version>()
const mockRevisions = new Map<string, Version[]>()
const mockPolls = new Map<string, number>()
const mockCanceled = new Set<string>()
const mockStates = new Map<string, Version['state']>()
const mockKeys = new Map<string, string>()
let mockAccepted: string | null = null
const mockReceipts = new Map<string, SimulationReceipt>()

export async function startRun(tripId: string, inputVersionId: string, mockCase: MockCase = 'baseline'): Promise<Run> {
  if (!USE_MOCK) {
    return api(`${root(tripId)}/runs/generate`, { method: 'POST', body: JSON.stringify({ input_version_id: inputVersionId }) })
  }
  await wait(300)
  const run = { ...fixtures[mockCase].queued_run, trip_id: tripId, input_version_id: inputVersionId }
  mockBaseVersion.set(tripId, fixtures[mockCase].version_response)
  mockPolls.set(run.run_id, 0)
  mockCanceled.delete(run.run_id)
  return run
}

export async function replanShorterCommute(base: Version): Promise<Run> {
  if (!USE_MOCK) {
    return api(`${root(base.trip_id)}/runs/replan`, {
      method: 'POST',
      body: JSON.stringify({ base_version_id: base.version_id, preferences: ['shorter commute'] }),
    })
  }

  await wait(300)
  const previous = mockRevisions.get(base.trip_id) ?? []
  const candidate: Version = {
    ...(revision as unknown as Version),
    trip_id: base.trip_id,
    input_version_id: base.input_version_id,
    base_version_id: base.version_id,
    version_id: crypto.randomUUID(),
    version_num: Math.max(base.version_num, ...previous.map(v => v.version_num)) + 1,
    state: 'Candidate',
  }
  mockRevisions.set(base.trip_id, [...previous, candidate])
  return {
    ...fixtures.baseline.terminal_run, trip_id: base.trip_id, input_version_id: base.input_version_id,
    run_id: crypto.randomUUID(), version_id: candidate.version_id,
  }
}

export async function getRun(tripId: string, runId: string): Promise<Run> {
  if (!USE_MOCK) return api(`${root(tripId)}/runs/${encodeURIComponent(runId)}`)
  await wait(300)
  const found = Object.values(fixtures).find(c => c.queued_run.run_id === runId)
  if (!found) throw new ApiError(404, 'Run not found.', 'NOT_FOUND')
  if (mockCanceled.has(runId)) return { ...found.queued_run, trip_id: tripId, status: 'Canceled' }
  const polls = (mockPolls.get(runId) ?? 0) + 1
  mockPolls.set(runId, polls)
  
  if (polls < 2) return { ...found.queued_run, trip_id: tripId, status: 'Running' }
  return { ...found.terminal_run, trip_id: tripId }
}

export async function stopRun(tripId: string, runId: string): Promise<Run> {
  if (!USE_MOCK) return api(`${root(tripId)}/runs/${encodeURIComponent(runId)}/stop`, { method: 'POST' })
  await wait(200)
  const found = Object.values(fixtures).find(c => c.queued_run.run_id === runId)
  if (!found) throw new ApiError(404, 'Run not found.', 'NOT_FOUND')
  
  if ((mockPolls.get(runId) ?? 0) >= 2) return { ...found.terminal_run, trip_id: tripId }
  mockCanceled.add(runId)
  return { ...found.queued_run, trip_id: tripId, status: 'Canceled' }
}

export async function getVersion(tripId: string, versionId: string): Promise<Version> {
  if (!USE_MOCK) return api(`${root(tripId)}/versions/${encodeURIComponent(versionId)}`)
  await wait(300)
  const found = (mockRevisions.get(tripId) ?? []).find(v => v.version_id === versionId)
    ?? mockVersions.find(v => v.version_id === versionId)
  if (!found) throw new ApiError(404, 'Version not found.', 'NOT_FOUND')
  return mockVersion(found, tripId)
}

function mockVersion(v: Version, tripId: string): Version {
  return { ...v, trip_id: tripId, state: mockStates.get(v.version_id) ?? v.state }
}

// 轮询直到终态：每秒一次（docs/09 规定的频率）。signal 用于离开页面时停止轮询。
export async function waitForRun(tripId: string, run: Run, onUpdate: (run: Run) => void, signal: AbortSignal): Promise<Run> {
  let current = run
  while (current.status === 'Queued' || current.status === 'Running') {
    await wait(1000)
    if (signal.aborted) throw new DOMException('Aborted', 'AbortError')
    current = await getRun(tripId, current.run_id)
    onUpdate(current)
  }
  return current
}

export async function listVersions(tripId: string): Promise<VersionList> {
  if (!USE_MOCK) return api(`${root(tripId)}/versions`)
  await wait(300)
  const base = mockBaseVersion.get(tripId)
  const versions = [...(mockRevisions.get(tripId) ?? []), ...(base ? [base] : mockVersions)]
    .sort((a, b) => b.version_num - a.version_num)
    .map(v => ({
      version_id: v.version_id, version_num: v.version_num, state: mockStates.get(v.version_id) ?? v.state,
      validation_status: v.validation.status, created_at: '2026-11-16T00:00:00Z',
    }))
  return { trip_id: tripId, current_accepted_version_id: mockAccepted, versions }
}

export async function acceptVersion(
  tripId: string, versionId: string, baseVersionId: string | null, idempotencyKey: string,
): Promise<Version> {
  if (!USE_MOCK) {
    return api(`${root(tripId)}/versions/${encodeURIComponent(versionId)}/accept`, {
      method: 'POST', headers: { 'Idempotency-Key': idempotencyKey },
      body: JSON.stringify({ base_version_id: baseVersionId }),
    })
  }
  await wait(300)
  const current = await getVersion(tripId, versionId)
  const usedFor = mockKeys.get(idempotencyKey)
  if (usedFor === versionId) return current
  if (usedFor) throw new ApiError(409, 'This Idempotency-Key was already used for another version.', 'IDEMPOTENCY_KEY_REUSED')
  if (current.state !== 'Candidate') throw new ApiError(409, `Only candidate versions can be accepted; this one is ${current.state}.`, 'VERSION_NOT_CANDIDATE')
  if (baseVersionId !== mockAccepted) throw new ApiError(409, 'Another version was accepted meanwhile. Reload and review again.', 'VERSION_CONFLICT', 'base_version_id')
  if (current.validation.status !== 'Valid against evidence') {
    throw new ApiError(422, `Only versions that are Valid against evidence can be accepted; this one is ${current.validation.status}.`, 'NOT_VALID')
  }
  if (mockAccepted) mockStates.set(mockAccepted, 'Historical')
  mockStates.set(versionId, 'Accepted')
  mockKeys.set(idempotencyKey, versionId)
  mockAccepted = versionId
  return { ...current, state: 'Accepted' }
}

export async function rejectVersion(tripId: string, versionId: string): Promise<Version> {
  if (!USE_MOCK) return api(`${root(tripId)}/versions/${encodeURIComponent(versionId)}/reject`, { method: 'POST' })
  await wait(300)
  const current = await getVersion(tripId, versionId)
  if (current.state === 'Rejected') return current
  if (current.state !== 'Candidate') throw new ApiError(409, `Only candidate versions can be rejected; this one is ${current.state}.`, 'VERSION_NOT_CANDIDATE')
  mockStates.set(versionId, 'Rejected')
  return { ...current, state: 'Rejected' }
}

export async function createSimulation(
  tripId: string, versionId: string, optionSourceId: string, idempotencyKey: string,
): Promise<SimulationReceipt> {
  if (!USE_MOCK) {
    return api(`${root(tripId)}/simulations`, {
      method: 'POST', headers: { 'Idempotency-Key': idempotencyKey },
      body: JSON.stringify({ version_id: versionId, option_source_id: optionSourceId, acknowledged: true }),
    })
  }
  await wait(400)
  const repeated = mockReceipts.get(idempotencyKey)
  if (repeated) return repeated
  if (versionId !== mockAccepted) throw new ApiError(409, 'Only your accepted plan can be handed off.', 'VERSION_NOT_ACCEPTED')
  const version = await getVersion(tripId, versionId)
  const option = version.evidence.find(e => e.source_id === optionSourceId)
  const hotel = option?.category === 'lodging'
  if (!option || !(hotel || option.category === 'transport')) {
    throw new ApiError(422, 'Choose a hotel or flight from this plan.', 'INVALID_OPTION', 'option_source_id')
  }
  const receipt: SimulationReceipt = {
    receipt_id: crypto.randomUUID(), trip_id: tripId, version_id: versionId, version_num: version.version_num,
    action_type: hotel ? 'simulate_hotel_selection' : 'simulate_flight_selection',
    option_source_id: optionSourceId,
    disclosed_amount: String(hotel ? option.payload.total : option.payload.price),
    currency: String(option.payload.currency), actual_charge: '0.00',
    mode: 'MOCK', external_sharing: 'none', acknowledged: true, created_at: new Date().toISOString(),
  }
  mockReceipts.set(idempotencyKey, receipt)
  return receipt
}
