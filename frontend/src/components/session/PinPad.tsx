import { useEffect, useRef, useState } from 'react'
import { Delete } from 'lucide-react'

interface Props { message: string; wrong: boolean; busy: boolean; onDone: (pin: string) => Promise<void> }

/** Four digits. Empties itself after every try. */
export default function PinPad({ message, wrong, busy, onDone }: Props) {
	const [pin, setPin] = useState('')
	const running = useRef(false)

	const press = async (key: string) => {
		if (busy || running.current || pin.length >= 4) return
		const next = pin + key
		setPin(next)
		if (next.length < 4) return
		running.current = true
		await onDone(next)
		running.current = false
		setPin('')
	}
	const erase = () => { if (!busy) setPin(p => p.slice(0, -1)) }

	useEffect(() => {
		const typed = (e: KeyboardEvent) => {
			if (/^[0-9]$/.test(e.key)) press(e.key)
			else if (e.key === 'Backspace') erase()
		}
		window.addEventListener('keydown', typed)
		return () => window.removeEventListener('keydown', typed)
	})

	const key = 'h-16 rounded-xl text-2xl font-semibold text-slate-900 dark:text-white border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 active:bg-slate-200 dark:active:bg-slate-700 touch-manipulation select-none'
	return (
		<div className="w-full max-w-xs mx-auto">
			<p className="flex justify-center gap-4 my-4" aria-label={`${pin.length} of 4 digits`}>
				{[0, 1, 2, 3].map(n => <i key={n} className={`w-4 h-4 rounded-full border-2 ${wrong && !pin ? 'border-red-600' : 'border-slate-500'} ${pin.length > n ? 'bg-slate-800 dark:bg-white' : ''}`} />)}
			</p>
			<p role="status" className={`min-h-[2.5rem] text-center text-sm font-semibold ${wrong ? 'text-red-700 dark:text-red-400' : 'text-slate-600 dark:text-slate-300'}`}>{busy ? 'Checking…' : message}</p>
			<div className="grid grid-cols-3 gap-3">
				{['1', '2', '3', '4', '5', '6', '7', '8', '9'].map(n => <button key={n} type="button" onClick={() => press(n)} className={key}>{n}</button>)}
				<span />
				<button type="button" onClick={() => press('0')} className={key}>0</button>
				<button type="button" aria-label="Erase" onClick={erase} className="h-16 flex items-center justify-center text-slate-600 dark:text-slate-300 touch-manipulation"><Delete className="w-6 h-6" /></button>
			</div>
		</div>
	)
}
