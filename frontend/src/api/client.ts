const BASE_URL = import.meta.env.VITE_API_BASE_URL ?? ''

export interface Account {
  id: string
  username: string
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message)
  }
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  if (init.body && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json')
  const response = await fetch(`${BASE_URL}${path}`, { ...init, credentials: 'include', headers })
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    if (body?.error?.code === 'AUTH_REQUIRED' && path !== '/api/v1/auth/me') {
      window.dispatchEvent(new Event('smarttrip-session-ended'))
    }
    throw new ApiError(response.status, body?.error?.message ?? `Request failed (${response.status}).`)
  }
  if (response.status === 204) return undefined as T
  return response.json() as Promise<T>
}
