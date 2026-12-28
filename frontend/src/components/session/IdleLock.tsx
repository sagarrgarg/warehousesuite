import { useEffect, useState } from 'react'
import { watchIdle } from '@/lib/session'

export const LockingScreen = () => (
	<div role="status" className="fixed inset-0 z-[90] bg-slate-100 dark:bg-slate-950 flex items-center justify-center text-base font-semibold text-slate-800 dark:text-slate-100">Locking…</div>
)

/** Locks every /pow page after the idle minutes, for a user with a PIN on this tablet. */
export default function IdleLock() {
	const [locking, setLocking] = useState(false)
	useEffect(() => watchIdle(setLocking), [])
	return locking ? <LockingScreen /> : null
}
