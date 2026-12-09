import { useState } from 'react'
import type { FormEvent } from 'react'
import { api, type Account } from '../api/client'

export default function AccountPage({ onSuccess }: { onSuccess: (account: Account) => void }) {
  const [register, setRegister] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    setError('')
    setBusy(true)
    try {
      const account = await api<Account>(`/api/v1/auth/${register ? 'register' : 'login'}`, {
        method: 'POST',
        body: JSON.stringify({ username: fields.get('username'), password: fields.get('password') }),
      })
      onSuccess(account)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not reach SmartTrip.')
    } finally {
      setBusy(false)
    }
  }

  return <main className="account-shell">
    <div className="account-brand">SmartTrip</div>
    <section className="account-card" aria-labelledby="account-heading">
      <h1 id="account-heading">{register ? 'Create an account' : 'Sign in'}</h1>
      <p>{register ? 'Save your trips under your own username.' : 'Sign in to open your trips.'}</p>
      <form key={String(register)} onSubmit={submit}>
        <label htmlFor="username">Username</label>
        <input id="username" name="username" autoComplete="username" autoCapitalize="none"
          spellCheck={false} required maxLength={register ? 32 : 128} aria-describedby={register ? 'username-help' : undefined} />
        {register && <small id="username-help">3–32 letters, numbers or underscores.</small>}
        <label htmlFor="password">Password</label>
        <input id="password" name="password" type="password" autoComplete={register ? 'new-password' : 'current-password'}
          required minLength={register ? 10 : 1} maxLength={128} aria-describedby={register ? 'password-help' : undefined} />
        {register && <small id="password-help">Use 10–128 characters.</small>}
        {error && <p className="account-error" role="alert">{error}</p>}
        <button className="account-primary" disabled={busy}>{busy ? 'Please wait…' : register ? 'Create account' : 'Sign in'}</button>
      </form>
      <button className="account-switch" type="button" disabled={busy}
        onClick={() => { setRegister(!register); setError('') }}>
        {register ? 'Already registered? Sign in' : 'Create an account'}
      </button>
    </section>
  </main>
}
