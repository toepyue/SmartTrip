import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api } from '../api/client'
import { usePageTitle } from '../lib/usePageTitle'
import { ArrowRight, CalendarDays, LoaderCircle, Plane, Send, UserRound } from 'lucide-react'
import '../chat.css'

const examples = [
  { to: '纽约', request: '下个月 18 日从上海去纽约，22 日回来，希望机票便宜一点。' },
  { to: '东京', request: '下个月 10 日从上海飞东京，13 日回上海，只考虑直飞。' },
  { to: '伦敦', request: '下个月 8 日从上海出发去伦敦，14 日返回，希望总飞行时间短一些。' },
]

type Reply = { kind: 'clarification'; question: string; context: Record<string, unknown> }
  | { kind: 'planned'; trip_id: string; version_id: string; run_id: string }

type Turn = { message: string; answer: string }

export default function LiveFlightPage() {
  usePageTitle('旅行规划助手')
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
      setError(cause instanceof Error ? cause.message : '暂时连不上规划助手，请再试一次。')
    } finally {
      sending.current = false
      setPending(false)
    }
  }

  return (
    <section lang="zh-CN" className="flight-chat">
      <header className="flight-intro">
        <span className="flight-mark" aria-hidden="true"><Plane size={26} /></span>
        <h1>旅行规划助手</h1>
        <p>说说你想去哪里，我会查找往返航班、比较报价，帮你排好行程。</p>
        <div className="flight-scope">
          <span><UserRound size={16} aria-hidden />1 位成人</span>
          <span><CalendarDays size={16} aria-hidden />往返 1–7 天</span>
        </div>
      </header>

      <div className="st-card flight-room">
        <div role="log" aria-label="规划对话" className="flight-log">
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
          <label htmlFor="trip-message">{question ? '回复助手' : '你打算去哪里？'}</label>
          <textarea ref={messageRef} id="trip-message" value={message} onChange={e => setMessage(e.target.value)}
            readOnly={pending} rows={3} maxLength={1500} aria-describedby="flight-source"
            placeholder={question ? '接着说就好…' : '比如，下个月 18 日从上海去纽约，22 日回来，机票便宜一点。'} />
          {!question && !message && (
            <div className="flight-examples">
              <span>试试这些行程</span>
              {examples.map(example => (
                <button key={example.to} type="button" disabled={pending}
                  onClick={() => { setMessage(example.request); messageRef.current?.focus() }}>
                  上海 <ArrowRight size={14} aria-hidden /> {example.to}
                </button>
              ))}
            </div>
          )}
          {error && <p role="alert" className="chat-error">
            {error} <Link to="/trips/new">使用机票与酒店综合规划</Link>
          </p>}
          <footer>
            <p id="flight-source">发送后，DeepSeek 会读取这段需求。航班和人民币报价由 Google Flights（SerpApi）提供。</p>
            <button disabled={pending || !message.trim()} className="chat-primary">
              {pending ? <LoaderCircle size={17} className="motion-safe:animate-spin" aria-hidden /> : <Send size={17} aria-hidden />}
              {pending ? '正在规划…' : '发送给助手'}
            </button>
          </footer>
        </form>
      </div>
    </section>
  )
}
