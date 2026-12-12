// 规划运行与版本读取（docs/09 “启动、轮询与前端调用”）。
// 模拟模式下依次返回 queued_run → terminal_run → version_response（东京三例），与真实接口形状一致。
import { api, ApiError } from './client'
import { USE_MOCK } from './trips'
import cases from './mocks/tokyoCases.json'
import type { Run, Version, VersionList } from '../types/smarttrip'

export type MockCase = 'baseline' | 'transfer_conflict' | 'missing_fx'
export const MOCK_CASES: { id: MockCase; label: string }[] = [
  { id: 'baseline', label: 'Normal (total 4,800)' },
  { id: 'transfer_conflict', label: 'Time conflict (arrives 10:40)' },
  { id: 'missing_fx', label: 'Missing exchange rate' },
]

const fixtures = cases as unknown as Record<MockCase, { queued_run: Run; terminal_run: Run; version_response: Version }>
const root = (tripId: string) => `/api/v1/trips/${encodeURIComponent(tripId)}`
const wait = (ms: number) => new Promise(resolve => setTimeout(resolve, ms))
const mockPolls = new Map<string, number>()
const mockCanceled = new Set<string>()

export async function startRun(tripId: string, inputVersionId: string, mockCase: MockCase = 'baseline'): Promise<Run> {
  if (!USE_MOCK) {
    return api(`${root(tripId)}/runs/generate`, { method: 'POST', body: JSON.stringify({ input_version_id: inputVersionId }) })
  }
  await wait(300)
  const run = { ...fixtures[mockCase].queued_run, trip_id: tripId, input_version_id: inputVersionId }
  mockPolls.set(run.run_id, 0)
  mockCanceled.delete(run.run_id)
  return run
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
  const found = Object.values(fixtures).find(c => c.version_response.version_id === versionId)
  if (!found) throw new ApiError(404, 'Version not found.', 'NOT_FOUND')
  return { ...found.version_response, trip_id: tripId }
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
  const versions = Object.values(fixtures)
    .map(c => c.version_response)
    .sort((a, b) => b.version_num - a.version_num)
    .map(v => ({
      version_id: v.version_id, version_num: v.version_num, state: v.state,
      validation_status: v.validation.status, created_at: '2026-11-16T00:00:00Z',
    }))
  return { trip_id: tripId, current_accepted_version_id: null, versions }
}
