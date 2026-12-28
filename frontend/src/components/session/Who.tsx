import { useState } from 'react'
import { ArrowLeft } from 'lucide-react'
import { API } from '@/lib/api'
import { quick, touched, type Person } from '@/lib/session'
import PinPad from './PinPad'

export const initials = (name: string) => name.split(/\s+/).filter(Boolean).slice(0, 2).map(w => w[0].toUpperCase()).join('')
const PASSWORD_PAGE = '/login?redirect-to=/pow'
const QUIET = 'min-h-[48px] px-4 text-sm font-semibold text-blue-700 dark:text-blue-400 touch-manipulation'

/** The names on this tablet. Tap yours, enter the PIN. */
export default function Who() {
	const [person, setPerson] = useState<Person | null>(null)
	const [message, setMessage] = useState('')
	const [wrong, setWrong] = useState(false)
	const [busy, setBusy] = useState(false)
	const [needsPassword, setNeedsPassword] = useState<string | null>(null)

	const choose = (p: Person) => {
		setPerson(p)
		setWrong(false)
		setMessage('Enter your PIN')
		setNeedsPassword(p.ready ? null : p.id)
	}

	const check = async (pin: string) => {
		setBusy(true)
		try {
			const res = await fetch(`/api/method/${API.pinLogin}`, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Frappe-CSRF-Token': (window as any).csrf_token ?? '' }, body: JSON.stringify({ person: person!.id, pin }) })
			const answer = (await res.json().catch(() => ({})))?.message
			if (res.status === 429) { setWrong(true); setMessage('Too many tries. Wait a minute.') }
			else if (!res.ok) { location.reload(); return } // somebody logged in meanwhile, in another tab
			else if (answer?.ok) { touched(true); location.replace('/pow'); return }
			else if (!answer?.left) setNeedsPassword(person!.id)
			else { setWrong(true); setMessage(`Wrong PIN. ${answer.left} ${answer.left === 1 ? 'try' : 'tries'} left`) }
		} catch {
			setWrong(true)
			setMessage('No connection. Logging in needs one.')
		}
		setBusy(false)
	}

	return (
		<main className="min-h-dvh bg-slate-100 dark:bg-slate-950 flex flex-col items-center justify-center p-4">
			{person ? (
				<section className="w-full max-w-sm text-center">
					<button type="button" onClick={() => setPerson(null)} className={`${QUIET} inline-flex items-center gap-1`}><ArrowLeft className="w-4 h-4" /> All names</button>
					<h1 className="mt-2 text-xl font-bold text-slate-900 dark:text-white">{person.name}</h1>
					{needsPassword === person.id ? (
						<>
							<p className="mt-3 text-sm text-slate-700 dark:text-slate-300">Log in with your password once. Your PIN works again after that.</p>
							<a href={PASSWORD_PAGE} className="mt-5 h-14 rounded-lg bg-blue-700 text-white text-base font-bold flex items-center justify-center touch-manipulation">Log in with password</a>
						</>
					) : (
						<>
							<PinPad message={message} wrong={wrong} busy={busy} onDone={check} />
							<a href={PASSWORD_PAGE} className={`${QUIET} mt-3 inline-flex items-center`}>Forgot the PIN? Use your password</a>
						</>
					)}
				</section>
			) : (
				<section className="w-full max-w-2xl text-center">
					<h1 className="text-xl font-bold text-slate-900 dark:text-white">Who is working?</h1>
					<div className="mt-5 flex flex-wrap justify-center gap-3">
						{quick?.people.map(p => (
							<button key={p.id} type="button" onClick={() => choose(p)} className="w-[calc(50%-0.375rem)] sm:w-48 min-h-[112px] p-3 rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 active:bg-slate-200 dark:active:bg-slate-800 touch-manipulation">
								<span className="mx-auto w-12 h-12 rounded-full bg-slate-800 dark:bg-slate-200 text-white dark:text-slate-900 flex items-center justify-center font-bold">{initials(p.name)}</span>
								<span className="mt-2 block text-sm font-semibold text-slate-900 dark:text-white">{p.name}</span>
								{!p.ready && <span className="block text-xs text-slate-600 dark:text-slate-400">Password needed</span>}
							</button>
						))}
					</div>
					<a href={PASSWORD_PAGE} className={`${QUIET} mt-5 inline-flex items-center`}>Someone else? Log in with password</a>
				</section>
			)}
		</main>
	)
}
