import { useCallback, useState } from 'react'
import { pageUser, quick } from '@/lib/session'

const storageKey = (key: string) => `pow-open:${pageUser()}:${key}`

/**
 * State that says which screen is open. For a user with a PIN it is found again after the
 * lock, by the same user in the same tab only. Without PIN login it is plain state.
 */
export function useOpenScreen<T extends string>(key: string, restorable?: (value: string) => boolean) {
	const [value, setValue] = useState<T | null>(() => {
		if (!quick?.mine) return null
		try {
			const kept = sessionStorage.getItem(storageKey(key))
			return kept && (!restorable || restorable(kept)) ? kept as T : null
		} catch {
			return null
		}
	})
	const change = useCallback((next: T | null) => {
		setValue(next)
		if (!quick) return
		try {
			if (next) sessionStorage.setItem(storageKey(key), next)
			else sessionStorage.removeItem(storageKey(key))
		} catch { /* then the user opens the screen again */ }
	}, [key])
	return [value, change] as const
}
