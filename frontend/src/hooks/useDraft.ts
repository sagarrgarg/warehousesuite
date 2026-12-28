import { useCallback, useEffect, useRef, useState } from 'react'

const PREFIX = 'pow-draft'
const KEEP_DAYS = 14

/** The user this page was opened for. Drafts belong to that user only. */
export function pageUser(): string {
	const boot = (window as any).frappe?.boot
	const name = boot?.user?.name
	if (typeof name === 'string' && name) return name
	const cookie = document.cookie.split('; ').find(row => row.startsWith('user_id='))?.split('=')[1]
	return cookie ? decodeURIComponent(cookie) : ''
}

function storageKey(key: string): string {
	return `${PREFIX}:${pageUser()}:${key}`
}

export function readDraft<T>(key: string): T | null {
	try {
		const raw = localStorage.getItem(storageKey(key))
		if (!raw) return null
		const { at, value } = JSON.parse(raw)
		if (Date.now() - at > KEEP_DAYS * 86_400_000) return null
		return value as T
	} catch {
		return null
	}
}

function writeDraft(key: string, value: unknown) {
	try {
		localStorage.setItem(storageKey(key), JSON.stringify({ at: Date.now(), value }))
	} catch {
		/* storage full or blocked: the screen still works, only without a draft */
	}
}

export function dropDraft(key: string) {
	try { localStorage.removeItem(storageKey(key)) } catch { /* nothing to drop */ }
}

/** Keys of this user's drafts that start with ``start``, without the prefix. */
export function listDrafts(start: string): string[] {
	const head = storageKey(start)
	try {
		return Object.keys(localStorage).filter(k => k.startsWith(head)).map(k => k.slice(storageKey('').length))
	} catch {
		return []
	}
}

/**
 * State that survives a reload, a lost connection and a closed screen. Written at once, not
 * on close, so nothing depends on the page shutting down cleanly. ``done`` forgets it.
 */
export function useDraft<T>(key: string, initial: T) {
	const [value, setValue] = useState<T>(() => readDraft<T>(key) ?? initial)
	const touched = useRef(false)
	const finished = useRef(false)

	useEffect(() => {
		if (touched.current && !finished.current) writeDraft(key, value)
	}, [key, value])

	const change = useCallback((next: T | ((prev: T) => T)) => {
		touched.current = true
		setValue(next)
	}, [])

	const done = useCallback(() => {
		finished.current = true
		dropDraft(key)
	}, [key])

	return [value, change, done] as const
}
