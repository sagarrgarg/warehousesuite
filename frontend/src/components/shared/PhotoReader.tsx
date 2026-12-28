import { useRef, useState, type ReactNode } from 'react'
import { useFrappeFileUpload, useFrappePostCall } from 'frappe-react-sdk'
import { Camera, X } from 'lucide-react'
import { API, formatPowFetchError, unwrap } from '@/lib/api'
import { shrink } from './PhotoInput'

export type PhotoKind = 'number_plate' | 'driving_licence' | 'lorry_receipt' | 'supplier_bill' | 'eway_bill'

const LABELS: Record<string, string> = { vehicle_no: 'Vehicle number', driver_name: 'Driver name', lr_no: 'LR / bilty number', no: 'Number', date: 'Date', total: 'Total with GST' }

interface Props<T> {
	kind: PhotoKind
	label: string
	powProfileName: string
	supplier?: string
	/** Keep the photo as a private file. Without it the photo is read and forgotten. */
	onStored?: (url: string) => void
	onUse: (found: T) => void
	/** More to show than the plain values, for the lines of a bill. */
	extra?: (found: T) => ReactNode
	className?: string
}

const base64 = (file: File) => new Promise<string>((done, fail) => {
	const reader = new FileReader()
	reader.onload = () => done(String(reader.result).split(',')[1] ?? '')
	reader.onerror = () => fail(reader.error)
	reader.readAsDataURL(file)
})

/** Take a photo, see what was read, and take it over or not. Nothing is filled in before that. */
export default function PhotoReader<T extends object>({ kind, label, powProfileName, supplier, onStored, onUse, extra, className = '' }: Props<T>) {
	const input = useRef<HTMLInputElement>(null)
	const { upload } = useFrappeFileUpload()
	const { call } = useFrappePostCall<{ message: T }>(API.readPhoto)
	const [busy, setBusy] = useState(false)
	const [problem, setProblem] = useState('')
	const [found, setFound] = useState<T | null>(null)

	const read = async (file?: File) => {
		if (!file) return
		setBusy(true)
		setProblem('')
		try {
			const photo = await shrink(file)
			let source: { file_url: string } | { image: string }
			if (onStored) {
				const url = (await upload(photo, { isPrivate: true })).file_url
				onStored(url)
				source = { file_url: url }
			} else source = { image: await base64(photo) }
			const res = unwrap<T>(await call({ pow_profile: powProfileName, kind, supplier, ...source }))
			if (res && Object.keys(res).length) setFound(res)
			else setProblem('Nothing could be read clearly. Take a closer photo or type the values.')
		} catch (err) {
			setProblem(formatPowFetchError(err, 'The photo could not be read. Please type the values.'))
		} finally {
			setBusy(false)
		}
	}

	const values = found ? Object.entries(found).filter(([key]) => LABELS[key]) : []
	return (
		<div className={className}>
			<input ref={input} type="file" accept="image/*" capture="environment" hidden aria-label={label} onChange={e => { read(e.target.files?.[0]); e.target.value = '' }} />
			<button type="button" disabled={busy} onClick={() => input.current?.click()} className="w-full min-h-[48px] px-3 rounded-lg border border-slate-400 text-sm font-semibold text-slate-800 dark:text-slate-100 flex items-center justify-center gap-2 touch-manipulation">
				<Camera className="w-5 h-5 shrink-0" /> {busy ? 'Reading…' : label}
			</button>
			{problem && <p role="alert" className="mt-1 text-sm text-red-700 dark:text-red-400">{problem}</p>}
			{found && (
				<div className="fixed inset-0 z-[70] bg-black/50 flex items-end sm:items-center justify-center sm:p-4 text-left">
					<div role="dialog" aria-label="Read from the photo" className="bg-white dark:bg-slate-900 w-full sm:max-w-lg rounded-t-xl sm:rounded-xl flex flex-col max-h-[85dvh]">
						<div className="flex items-center px-4 pt-2">
							<h3 className="flex-1 text-sm font-bold text-slate-900 dark:text-white">Is this right?</h3>
							<button type="button" aria-label="Close" onClick={() => setFound(null)} className="w-11 h-11 -mr-2 flex items-center justify-center text-slate-500 touch-manipulation"><X className="w-5 h-5" /></button>
						</div>
						<div className="flex-1 overflow-y-auto px-4 pb-3 space-y-3">
							<p className="text-sm text-slate-700 dark:text-slate-300">Read from the photo. Compare it with the paper.</p>
							{values.length > 0 && (
								<dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
									{values.map(([key, value]) => (
										<div key={key} className="contents">
											<dt className="text-sm text-slate-600 dark:text-slate-400">{LABELS[key]}</dt>
											<dd className="text-base font-bold text-slate-900 dark:text-white break-words">{String(value)}</dd>
										</div>
									))}
								</dl>
							)}
							{extra?.(found)}
						</div>
						<div className="grid grid-cols-2 gap-2 px-4 pt-2 pb-[max(0.75rem,env(safe-area-inset-bottom))] border-t border-slate-200 dark:border-slate-700">
							<button type="button" onClick={() => setFound(null)} className="h-12 rounded-lg border border-slate-300 dark:border-slate-600 text-sm font-semibold text-slate-800 dark:text-slate-100 touch-manipulation">No, I will type</button>
							<button type="button" onClick={() => { onUse(found); setFound(null) }} className="h-12 rounded-lg bg-blue-700 text-white text-sm font-bold touch-manipulation">Yes, use these</button>
						</div>
					</div>
				</div>
			)}
		</div>
	)
}
