import { useEffect, useRef } from 'react'
import { useLocation } from 'react-router-dom'

export function usePageTitle(title: string | null, view = '') {
  const { pathname } = useLocation()
  const focusedPath = useRef<string | null>(null)
  useEffect(() => {
    if (!title) return
    document.title = `${title} – SmartTrip`
    const key = `${pathname}#${view}`
    if (focusedPath.current === key) return
    const heading = document.querySelector<HTMLElement>('main h1')
    if (!heading) return
    focusedPath.current = key
    heading.tabIndex = -1
    window.scrollTo(0, 0)
    heading.focus({ preventScroll: true })
  }, [title, pathname, view])
}
