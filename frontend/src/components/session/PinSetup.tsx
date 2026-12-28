import { useState } from 'react'
import { useFrappePostCall } from 'frappe-react-sdk'
import { API, formatPowFetchError } from '@/lib/api'
import PinPad from './PinPad'

/** Choose a PIN and enter it once more. */
export default function PinSetup({ onClose }: { onClose: () => void }) {
	const [first, setFirst] = useState('')
	const [message, setMessage] = useState('Choose 4 digits only you know')
	const [wrong, setWrong] = useState(false)
	const [busy, setBusy] = useState(false)
	const { call } = useFrappePostCall(API.setPin)

	const again = (why: string) => { setFirst(''); setWrong(true); setMessage(why) }
	const next = async (pin: string) => {
		setWrong(false)
		if (!first) { setFirst(pin); setMessage('Enter it once more'); return }
		if (first !== pin) { again('The two PINs are not the same. Start again.'); return }
		setBusy(true)
		try {
			await call({ pin })
			location.reload() // brings the menu and the lock for a user with a PIN
			return
		} catch (err) {
			again(formatPowFetchError(err, 'The PIN was not saved. Try again.'))
		}
		setBusy(false)
	}

	return (
		<div role="dialog" aria-label="Set your PIN" className="fixed inset-0 z-[80] bg-slate-100 dark:bg-slate-950 flex flex-col items-center justify-center p-4 text-center">
			<h1 className="text-xl font-bold text-slate-900 dark:text-white">Set your PIN</h1>
			<p className="mt-2 max-w-sm text-sm text-slate-700 dark:text-slate-300">Next time on this tablet, tap your name and enter the PIN. No password needed.</p>
			<PinPad message={message} wrong={wrong} busy={busy} onDone={next} />
			<button type="button" onClick={onClose} className="mt-3 min-h-[48px] px-4 text-sm font-semibold text-blue-700 dark:text-blue-400 touch-manipulation">Not now</button>
		</div>
	)
}
