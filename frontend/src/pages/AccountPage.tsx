import { useState, type FormEvent } from 'react'
import { ArrowRight, ArrowLeft, Eye, EyeOff, LoaderCircle, LockKeyhole, MapPin, UserRound } from 'lucide-react'
import { api, type Account } from '../api/client'
import Brand from '../components/Brand'
import { usePageTitle } from '../lib/usePageTitle'
import './AccountPage.css'

const places = [
  { name: 'Positano, Italy', art: '/positano.webp' },
  { name: 'Kyoto, Japan', art: '/kyoto.webp' },
  { name: 'Lauterbrunnen, Switzerland', art: '/alps.webp' },
]

function Postcards() {
  const [index, setIndex] = useState(0)
  const place = places[index]
  return <aside className="postcards" aria-label="Travel inspiration" aria-roledescription="carousel">
    <img key={place.art} className="postcard-art" src={place.art} alt="" />
    <div className="postcard-caption">
      <div>
        <p aria-live="polite" aria-atomic="true"><MapPin size={20} aria-hidden="true" />{place.name}</p>
        <div className="postcard-index" aria-hidden="true">
          {places.map((p, i) => <span className={i === index ? 'current' : ''} key={p.art} />)}
        </div>
      </div>
      <div className="postcard-buttons">
        <button type="button" aria-label="Previous destination"
          onClick={() => setIndex((index + places.length - 1) % places.length)}><ArrowLeft size={20} /></button>
        <button type="button" aria-label="Next destination"
          onClick={() => setIndex((index + 1) % places.length)}><ArrowRight size={20} /></button>
      </div>
    </div>
  </aside>
}

export default function AccountPage({ onSuccess }: { onSuccess: (account: Account) => void }) {
  const [register, setRegister] = useState(false)
  const [showPassword, setShowPassword] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  usePageTitle(register ? 'Create account' : 'Sign in', register ? 'register' : 'login')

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
    <div className="account-panel">
      <Brand />
      <section className="account-card" aria-labelledby="account-heading">
        <h1 id="account-heading">{register ? 'Create account' : 'Welcome back'}
          <svg viewBox="0 0 34 36" aria-hidden="true" width="34" height="36" fill="none" stroke="var(--gold)" strokeWidth="4.5" strokeLinecap="round">
            <path d="m4 14 4-10m5 16L26 9m-8 20 11-1"/>
          </svg>
        </h1>
        <p>{register ? 'Plan your first trip and save it to your account.' : 'Sign in to pick up where you left off.'}</p>
        <form key={String(register)} onSubmit={submit}>
          <div>
            <label htmlFor="username">Username</label>
            <div className="account-field">
              <UserRound aria-hidden="true" />
              <input id="username" name="username" autoComplete="username" autoCapitalize="none"
                placeholder={register ? 'Choose a username' : 'Enter your username'}
                spellCheck={false} required maxLength={register ? 32 : 128} aria-describedby={register ? 'username-help' : undefined} />
            </div>
            {register && <small id="username-help">3–32 letters, numbers or underscores.</small>}
          </div>
          <div>
            <label htmlFor="password">Password</label>
            <div className="account-field">
              <LockKeyhole aria-hidden="true" />
              <input id="password" name="password" type={showPassword ? 'text' : 'password'} autoComplete={register ? 'new-password' : 'current-password'}
                placeholder={register ? 'Create a password' : 'Enter your password'}
                required minLength={register ? 10 : 1} maxLength={128} aria-describedby={register ? 'password-help' : undefined} />
              <button type="button" aria-label={showPassword ? 'Hide password' : 'Show password'}
                onClick={() => setShowPassword(!showPassword)}>{showPassword ? <EyeOff /> : <Eye />}</button>
            </div>
            {register && <small id="password-help">Use 10–128 characters.</small>}
          </div>
          {error && <p className="account-error" role="alert">{error}</p>}
          <button className="primary-action" type="submit" disabled={busy}>
            {busy ? 'Please wait…' : register ? 'Create account' : 'Sign in'}
            {busy ? <LoaderCircle className="animate-spin" aria-hidden="true" /> : <ArrowRight size={19} aria-hidden="true" />}
          </button>
        </form>
        <p className="account-prompt">
          {register ? 'Already have an account?' : 'New to SmartTrip?'}{' '}
          <button className="account-switch" type="button" disabled={busy}
            onClick={() => { setRegister(!register); setShowPassword(false); setError('') }}>
            {register ? 'Sign in' : 'Create an account'}
          </button>
        </p>
      </section>
    </div>
    <Postcards />
  </main>
}
