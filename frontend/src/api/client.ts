// 强类型 API 客户端：自动附带 X-Session-Id（归属权校验）。
const BASE_URL = import.meta.env.VITE_API_BASE_URL ?? ''

const SESSION_KEY = 'smarttrip-session-id'

function sessionId(): string {
  let id = localStorage.getItem(SESSION_KEY)
  if (!id) {
    id = crypto.randomUUID()
    localStorage.setItem(SESSION_KEY, id)
  }
  return id
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message)
  }
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE_URL}${path}`, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      'X-Session-Id': sessionId(),
      ...(init?.headers ?? {}),
    },
  })
  if (!res.ok) {
    throw new ApiError(res.status, `API ${res.status}: ${await res.text()}`)
  }
  return res.json() as Promise<T>
}
