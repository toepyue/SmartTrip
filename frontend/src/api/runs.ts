// 规划运行与版本读取（docs/09 “启动、轮询与前端调用”）。
// 模拟模式下依次返回 queued_run → terminal_run → version_response（东京三例），与真实接口形状一致。
import { api, ApiError } from './client'
import { USE_MOCK } from './trips'
import cases from './mocks/tokyoCases.json'
import type { Run, Version } from '../types/smarttrip'

export type MockCase = 'baseline' | 'transfer_conflict' | 'missing_fx'
export const MOCK_CASES: { id: MockCase; label: string }[] = [
  { id: 'baseline', label: 'Normal (total 4,800)' },
  { id: 'transfer_conflict', label: 'Time conflict (arrives 10:40)' },
  { id: 'missing_fx', label: 'Missing exchange rate' },
]

const fixtures = cases as unknown as Record<MockCase, { queued_run: Run; terminal_run: Run; version_response: Version }>
const root = (tripId: string) => `/api/v1/trips/${encodeURIComponent(tripId)}`
const wait = (ms: number) => new Promise(resolve => setTimeout(resolve, ms))
const mockPolls = new Map<string, number>() // run_id → 已轮询次数

export async function startRun(tripId: string, inputVersionId: string, mockCase: MockCase = 'baseline'): Promise<Run> {
  if (!USE_MOCK) {
    return api(`${root(tripId)}/runs/generate`, { method: 'POST', body: JSON.stringify({ input_version_id: inputVersionId }) })
  }
  await wait(300)
  const run = { ...fixtures[mockCase].queued_run, trip_id: tripId, input_version_id: inputVersionId }
  mockPolls.set(run.run_id, 0)
  return run
}

export async function getRun(tripId: string, runId: string): Promise<Run> {
  if (!USE_MOCK) return api(`${root(tripId)}/runs/${encodeURIComponent(runId)}`)
  await wait(300)
  const found = Object.values(fixtures).find(c => c.queued_run.run_id === runId)
  if (!found) throw new ApiError(404, 'Run not found.', 'NOT_FOUND')
  const polls = (mockPolls.get(runId) ?? 0) + 1
  mockPolls.set(runId, polls)
  // 第一次轮询返回 Running，之后返回终态，模拟真实运行的进度
  if (polls < 2) return { ...found.queued_run, trip_id: tripId, status: 'Running' }
  return { ...found.terminal_run, trip_id: tripId }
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
