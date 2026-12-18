import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api, ApiError } from '../api/client'
import { usePageTitle } from '../lib/usePageTitle'
import { ArrowRight, CalendarDays, LoaderCircle, Plane, Send, UserRound } from 'lucide-react'
import '../chat.css'

const examples = [
  { to: 'New York', request: 'Find the lowest fare from Shanghai to New York next month, leaving on the 18th and returning on the 22nd.' },
  { to: 'Tokyo', request: 'Fly nonstop from Shanghai to Tokyo next month, leaving on the 10th and returning on the 13th.' },
  { to: 'London', request: 'Fly from Shanghai to London next month, leaving on the 8th and returning on the 20th. I prefer fewer stops.' },
]

type Reply = { kind: 'clarification'; question: string; context: Record<string, unknown> }
  | { kind: 'planned'; trip_id: string; version_id: string; run_id: string }

type Turn = { message: string; answer: string }

export default function LiveFlightPage() {
  usePageTitle('Flight chat')
  const navigate = useNavigate()
  const last = useRef({ body: '', key: '' })
  const sending = useRef(false)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [context, setContext] = useState<Record<string, unknown>>({})
  const [turns, setTurns] = useState<Turn[]>([])
  const question = turns[turns.length - 1]?.answer ?? ''

  const messageRef = useRef<HTMLTextAreaElement>(null)
  const latestReply = useRef<HTMLParagraphElement>(null)

  useEffect(() => {
    if (turns.length) {
      messageRef.current?.focus({ preventScroll: true })
      latestReply.current?.scrollIntoView({ block: 'nearest' })
    }
  }, [turns.length])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const text = message.trim()
    if (sending.current || !text) return
    const body = JSON.stringify({ message: text, context, last_question: question,
      timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC', model_consent: true })
    if (body !== last.current.body) last.current = { body, key: crypto.randomUUID() }
    sending.current = true
    setPending(true)
    setError('')
    try {
      const result = await api<Reply>('/api/v1/flight-itineraries/agent', {
        method: 'POST', body, headers: { 'Idempotency-Key': last.current.key },
      })
      if (result.kind === 'planned') {
        navigate('/trips/' + result.trip_id + '?version=' + result.version_id)
      } else {
        setTurns(previous => [...previous, { message: text, answer: result.question }])
        setContext(result.context)
        setMessage('')
      }
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : 'Could not reach the flight assistant. Please try again.')
    } finally {
      sending.current = false
      setPending(false)
    }
  }

  return (
    <section lang="en" className="flight-chat">
      <header className="flight-intro">
        <span className="flight-mark" aria-hidden="true"><Plane size={26} /></span>
        <h1>Flight chat</h1>
        <p>Tell me where and when you want to fly. I’ll compare fares and build your itinerary.</p>
        <div className="flight-scope">
          <span><UserRound size={16} aria-hidden />1 adult</span>
          <span><CalendarDays size={16} aria-hidden />Round trip</span>
        </div>
      </header>

      <div className="st-card flight-room">
        <div role="log" aria-label="Flight planning conversation" className="flight-log">
          {turns.map((turn, i) => (
            <div key={i} className="grid gap-4">
              <p className="chat-bubble chat-user">{turn.message}</p>
              <div className="flex items-start gap-3">
                <img src="/pin.svg" width="22" height="27" className="mt-2 shrink-0" alt="SmartTrip" />
                <p className="chat-bubble" ref={i === turns.length - 1 ? latestReply : null}>{turn.answer}</p>
              </div>
            </div>
          ))}
        </div>
        <form onSubmit={submit} aria-busy={pending}>
          <label htmlFor="trip-message">{question ? 'Your reply' : 'Where would you like to fly?'}</label>
          <textarea ref={messageRef} id="trip-message" value={message} onChange={e => setMessage(e.target.value)}
            readOnly={pending} rows={3} maxLength={1500} aria-describedby="flight-source"
            placeholder={question ? 'Type your reply…' : examples[0].request} />
          {!question && !message && (
            <div className="flight-examples">
              <span>Try a route</span>
              {examples.map(example => (
                <button key={example.to} type="button" disabled={pending}
                  onClick={() => { setMessage(example.request); messageRef.current?.focus() }}>
                  Shanghai <ArrowRight size={14} aria-hidden /> {example.to}
                </button>
              ))}
            </div>
          )}
          {error && <p role="alert" className="chat-error">
            {error} <Link to="/trips/new">Plan a trip with flights and hotels</Link>
          </p>}
          <footer>
            <p id="flight-source">DeepSeek reads your message. We send your route and dates to a flight provider and show the total in CNY.</p>
            <button disabled={pending || !message.trim()} className="chat-primary">
              {pending ? <LoaderCircle size={17} className="motion-safe:animate-spin" aria-hidden /> : <Send size={17} aria-hidden />}
              {pending ? 'Planning…' : 'Send message'}
            </button>
          </footer>
        </form>
      </div>
    </section>
  )
}
