import { useEffect, useState } from 'react'
import { useParams } from 'react-router-dom'
import { api } from '../api/client'

export default function ItineraryPage() {
  const { id } = useParams()
  const [result, setResult] = useState<{ title?: string; error?: string }>({})
  useEffect(() => {
    const controller = new AbortController()
    setResult({})
    api<{ title: string }>(`/api/v1/trips/${encodeURIComponent(id ?? '')}`, { signal: controller.signal })
      .then(trip => setResult({ title: trip.title }))
      .catch(e => { if (!controller.signal.aborted) setResult({ error: e.message }) })
    return () => controller.abort()
  }, [id])
  if (result.error) return <p role="alert">{result.error}</p>
  return <section>{result.title ? <h1>{result.title}</h1> : <p>Loading trip…</p>}</section>
}
