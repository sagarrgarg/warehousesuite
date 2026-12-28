import { ArrowLeft, Check } from 'lucide-react'

/** Full-screen frame of the Dispatch and GRN screens. */
export const SCREEN = 'fixed inset-0 z-50 bg-white dark:bg-slate-950 flex flex-col animate-fade-in'
export const INPUT = 'w-full h-12 px-3 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-base font-medium text-slate-900 dark:text-white'

export function ScreenHeader({ title, sub, onBack }: { title: string; sub?: string; onBack: () => void }) {
	return (
		<header className="shrink-0 bg-slate-50 dark:bg-slate-900 border-b border-slate-200 dark:border-slate-700 flex items-center gap-2 px-2 py-1.5 pt-[max(0.375rem,env(safe-area-inset-top))]">
			<button type="button" aria-label="Back" onClick={onBack} className="w-11 h-11 flex items-center justify-center rounded text-slate-800 dark:text-white touch-manipulation"><ArrowLeft className="w-5 h-5" /></button>
			<div className="flex-1 min-w-0">
				<h2 className="text-sm font-bold text-slate-900 dark:text-white truncate">{title}</h2>
				{sub && <p className="text-xs text-slate-600 dark:text-slate-400 truncate">{sub}</p>}
			</div>
		</header>
	)
}

interface TextFieldProps {
	label: string
	value: string
	onChange: (v: string) => void
	upper?: boolean
	type?: 'text' | 'date'
	numeric?: boolean
	max?: string
	placeholder?: string
}

export function TextField({ label, value, onChange, upper, type = 'text', numeric, max, placeholder }: TextFieldProps) {
	const clean = (v: string) => upper ? v.toUpperCase() : numeric ? v.replace(/[^0-9.]/g, '') : v
	return (
		<label className="block text-sm font-semibold text-slate-900 dark:text-white">{label}
			<input type={type} value={value} max={max} placeholder={placeholder} inputMode={numeric ? 'decimal' : undefined} onChange={e => onChange(clean(e.target.value))} autoComplete="off" autoCapitalize={upper ? 'characters' : 'words'} className={`mt-1 ${INPUT}`} />
		</label>
	)
}

export function DoneScreen({ text, note, nextLabel, onNext, onClose }: { text: string; note?: string; nextLabel: string; onNext: () => void; onClose: () => void }) {
	return (
		<div className={`${SCREEN} items-center justify-center p-6 text-center`}>
			<div className="w-16 h-16 rounded-full bg-emerald-700 text-white flex items-center justify-center"><Check className="w-8 h-8" /></div>
			<h2 className="mt-4 text-lg font-bold text-slate-900 dark:text-white">Saved for accounts</h2>
			<p className="mt-1 text-sm text-slate-700 dark:text-slate-300">{text}</p>
			{note && <p className="mt-1 text-sm font-semibold text-amber-800 dark:text-amber-300">{note}</p>}
			<button type="button" onClick={onNext} className="mt-6 h-12 w-full max-w-xs rounded-lg bg-blue-700 text-white font-bold touch-manipulation">{nextLabel}</button>
			<button type="button" onClick={onClose} className="mt-2 h-12 w-full max-w-xs rounded-lg font-semibold text-slate-700 dark:text-slate-200 touch-manipulation">Back to the dashboard</button>
		</div>
	)
}
