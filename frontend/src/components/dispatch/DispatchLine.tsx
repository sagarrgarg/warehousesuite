import { memo } from 'react'
import { Replace } from 'lucide-react'
import type { PickedItem } from '@/components/shared/ItemPickerSheet'

export interface OrderLine {
	so_detail: string
	idx: number
	item_code: string
	item_name: string
	uom: string
	ordered: number
	delivered: number
	closed: number
	waiting: number
	pending: number
	warehouse: string
	remark: string
	in_stock: number
	whole: 0 | 1
}

/** What the person changed on a line. Lines without an entry are loaded as ordered. */
export interface LineEntry {
	loaded: string
	other?: PickedItem | null
	/** What was pending when the entry was made: a later difference is pointed out. */
	seen: number
}

export type Kind = 'As ordered' | 'Less' | 'More' | 'Changed' | 'Not loaded'

export function kindOf(line: OrderLine, entry?: LineEntry): Kind {
	if (!entry) return 'As ordered'
	if (entry.other) return 'Changed'
	const loaded = parseFloat(entry.loaded) || 0
	if (!loaded) return 'Not loaded'
	if (Math.abs(loaded - line.pending) < 0.0005) return 'As ordered'
	return loaded > line.pending ? 'More' : 'Less'
}

const TONE: Record<Kind, string> = {
	'As ordered': 'border-l-transparent',
	Less: 'border-l-amber-500 bg-amber-50/70 dark:bg-amber-950/20',
	'Not loaded': 'border-l-red-500 bg-red-50/70 dark:bg-red-950/20',
	More: 'border-l-blue-500 bg-blue-50/70 dark:bg-blue-950/20',
	Changed: 'border-l-violet-500 bg-violet-50/70 dark:bg-violet-950/20',
}

interface Props {
	line: OrderLine
	entry?: LineEntry
	onLoaded: (line: OrderLine, value: string | null) => void
	onChangeItem: (line: OrderLine) => void
}

function DispatchLine({ line, entry, onLoaded, onChangeItem }: Props) {
	const kind = kindOf(line, entry)
	const value = entry ? entry.loaded : String(line.pending)
	const difference = (parseFloat(value) || 0) - line.pending
	const stale = entry && Math.abs(entry.seen - line.pending) > 0.0005
	return (
		<div data-line={line.idx} className={`border-l-4 ${TONE[kind]} px-3 py-2 border-b border-b-slate-200 dark:border-b-slate-800 [content-visibility:auto] [contain-intrinsic-size:auto_72px]`}>
			<div className="flex items-center gap-2">
				<div className="flex-1 min-w-0">
					<p className="text-sm font-semibold leading-snug text-slate-900 dark:text-white">{line.item_name}</p>
					<p className="text-xs text-slate-600 dark:text-slate-400 tabular-nums">
						Pending <b className="text-slate-900 dark:text-slate-100">{line.pending} {line.uom}</b>
						{line.ordered !== line.pending && <> of {line.ordered}</>}
						{line.delivered > 0 && <> · sent {line.delivered}</>}
						{line.waiting > 0 && <> · {line.waiting} with accounts</>}
						<span className={line.in_stock < line.pending ? 'text-red-700 dark:text-red-400' : ''}> · stock {line.in_stock}</span>
					</p>
					{line.remark && <p className="text-xs font-medium text-amber-800 dark:text-amber-300">Note: {line.remark}</p>}
				</div>
				<button type="button" onClick={() => onLoaded(line, entry && !entry.other && value === '0' ? null : '0')} aria-label={`None of ${line.item_name}`}
					className="h-12 min-w-[44px] px-1 rounded-lg text-xs font-semibold text-slate-600 dark:text-slate-300 border border-slate-300 dark:border-slate-600 touch-manipulation">None</button>
				<div className="relative">
					<input inputMode={line.whole ? 'numeric' : 'decimal'} aria-label={`Loaded ${line.item_name}`} value={value}
						onFocus={e => e.target.select()}
						onChange={e => onLoaded(line, line.whole ? e.target.value.replace(/[^0-9]/g, '') : e.target.value.replace(',', '.').replace(/[^0-9.]/g, ''))}
						className="w-20 h-12 rounded-lg border-2 border-slate-300 dark:border-slate-600 focus:border-blue-600 bg-white dark:bg-slate-800 text-center text-lg font-bold tabular-nums text-slate-900 dark:text-white outline-none" />
				</div>
				<button type="button" onClick={() => onChangeItem(line)} aria-label={`Change item ${line.item_name}`} title="Change item"
					className={`h-12 w-12 flex flex-col items-center justify-center rounded-lg border touch-manipulation ${entry?.other ? 'bg-violet-700 border-violet-700 text-white' : 'border-slate-300 dark:border-slate-600 text-slate-600 dark:text-slate-300'}`}>
					<Replace className="w-4 h-4" /><span className="text-[10px] leading-tight">Change</span>
				</button>
			</div>
			{(kind !== 'As ordered' || stale) && (
				<p className="mt-1 text-xs font-semibold text-slate-800 dark:text-slate-200 tabular-nums">
					{entry?.other
						? <>{(parseFloat(value) || 0) > 0 && <>{value} {line.uom} as ordered + </>}{entry.other.qty} {entry.other.uom} {entry.other.item_name} instead</>
						: kind === 'Not loaded' ? 'Not loaded'
							: kind !== 'As ordered' && `${Math.abs(+difference.toFixed(3))} ${line.uom} ${difference > 0 ? 'more' : 'less'}`}
					{stale && <span className="text-red-700 dark:text-red-400"> Pending was {entry!.seen} when you entered this.</span>}
				</p>
			)}
		</div>
	)
}

export default memo(DispatchLine)
