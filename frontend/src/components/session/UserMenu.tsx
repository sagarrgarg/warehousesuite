import { useState } from 'react'
import { useFrappePostCall } from 'frappe-react-sdk'
import { toast } from 'sonner'
import ConfirmDialog from '@/components/ConfirmDialog'
import { API, formatPowFetchError } from '@/lib/api'
import { lock, pageUser, quick } from '@/lib/session'
import PinSetup from './PinSetup'
import { initials } from './Who'
import { LockingScreen } from './IdleLock'

const ITEM = 'w-full min-h-[48px] px-4 text-left text-sm font-semibold text-slate-900 dark:text-white hover:bg-slate-100 dark:hover:bg-slate-700 touch-manipulation'
const ASKED = () => `pow-pin-asked:${pageUser()}`

/** Who is logged in, switching, and the PIN. Not there when PIN login is switched off. */
export default function UserMenu() {
	return quick ? <Menu /> : null
}

function Menu() {
	const [open, setOpen] = useState(false)
	const [removing, setRemoving] = useState(false)
	const [locking, setLocking] = useState(false)
	// Offered once after the password login; later it is in the menu.
	const [pin, setPin] = useState(() => !!quick?.can_set && !quick.mine && !sessionStorage.getItem(ASKED()))
	const { call: forget } = useFrappePostCall(API.forgetPin)
	const name = quick?.name ?? ''

	const leave = async () => {
		setOpen(false)
		setLocking(true)
		const problem = await lock()
		if (problem) { setLocking(false); toast.error(problem) }
	}
	const remove = async () => {
		setRemoving(false)
		try { await forget({}) } catch (err) { toast.error(formatPowFetchError(err, 'The PIN was not removed.')); return }
		leave()
	}

	return (
		<div className="relative">
			<button type="button" aria-label={`User: ${name}`} aria-expanded={open} onClick={() => setOpen(o => !o)} className="h-9 min-w-9 flex items-center gap-1.5 rounded-full sm:pr-2 touch-manipulation">
				<span className="w-8 h-8 rounded-full bg-slate-800 dark:bg-slate-200 text-white dark:text-slate-900 text-xs font-bold flex items-center justify-center">{initials(name)}</span>
				<span className="hidden sm:inline text-xs font-semibold text-slate-900 dark:text-white">{name.split(' ')[0]}</span>
			</button>
			{open && <div className="fixed inset-0 z-40" onClick={() => setOpen(false)} />}
			{open && (
				<div className="fixed right-2 top-12 z-50 w-64 py-1 rounded-xl border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 shadow-lg">
					<p className="px-4 py-2 text-sm text-slate-600 dark:text-slate-300">{name}</p>
					<button type="button" onClick={leave} className={ITEM}>{quick?.mine || quick?.people.length ? 'Switch user' : 'Log out'}</button>
					{quick?.can_set && <button type="button" onClick={() => { setOpen(false); setPin(true) }} className={ITEM}>{quick.mine ? 'Change my PIN' : 'Set a PIN for this tablet'}</button>}
					{quick?.allowed && !quick.can_set && !quick.mine && <p className="px-4 py-2 text-xs text-slate-600 dark:text-slate-400">To set a PIN, log out and log in with your password.</p>}
					{quick?.mine && <button type="button" onClick={() => { setOpen(false); setRemoving(true) }} className={`${ITEM} text-red-700 dark:text-red-400`}>Remove my PIN from this tablet</button>}
				</div>
			)}
			<ConfirmDialog open={removing} title="Remove your PIN?" message={<p className="text-sm">Next time you log in here with your password.</p>} confirmLabel="Remove" cancelLabel="Keep it" variant="danger" onConfirm={remove} onCancel={() => setRemoving(false)} />
			{pin && <PinSetup onClose={() => { sessionStorage.setItem(ASKED(), '1'); setPin(false) }} />}
			{locking && <LockingScreen />}
		</div>
	)
}
