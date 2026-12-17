import { useRef, useState, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api } from '../api/client'
import { usePageTitle } from '../lib/usePageTitle'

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

  return <section lang="zh-CN" className="mx-auto grid max-w-2xl gap-5">
    <header className="grid gap-2">
      <h1>旅行规划助手</h1>
      <p>告诉我你想怎么出行，我会为你查往返航班、比较报价，再把合适的航班排进行程。</p>
    </header>
    {turns.length > 0 && <div role="log" aria-label="规划对话" className="grid gap-4">
      {turns.map((turn, i) => <div key={i} className="grid gap-2">
        <p className="justify-self-end whitespace-pre-wrap break-words rounded-xl bg-[#e2efe9] px-4 py-3">{turn.message}</p>
        <p className="rounded-xl border border-[#cddad5] bg-white px-4 py-3">{turn.answer}</p>
      </div>)}
    </div>}
    <form onSubmit={submit} aria-busy={pending} className="grid gap-3 rounded-xl border border-[#cddad5] bg-white p-5">
      <label htmlFor="trip-message" className="font-semibold">{question ? '回复助手' : '你打算去哪里？'}</label>
      <textarea id="trip-message" value={message} onChange={e => setMessage(e.target.value)} readOnly={pending}
        className="w-full resize-y rounded-md border border-[#71837e] px-3 py-3" rows={3} maxLength={1500}
        placeholder={question ? '接着说就好…' : '比如：下个月 18 日从上海去纽约，22 日回来，机票便宜一点。'} />
      <p className="text-sm text-[#4e615b]">发送后，DeepSeek 会读取这段需求；航班和人民币报价由 Google Flights（SerpApi）提供。支持一位成人、1–7 天的往返行程。</p>
      {error && <p role="alert" className="font-semibold text-[#8f2632]">{error} <Link className="underline" to="/trips/new">使用机票与酒店综合规划</Link></p>}
      <button disabled={pending || !message.trim()} className="justify-self-end rounded-md bg-[#086053] px-5 py-2.5 font-semibold text-white disabled:opacity-60">
        {pending ? '正在规划…' : '发送给助手'}
      </button>
    </form>
  </section>
}
