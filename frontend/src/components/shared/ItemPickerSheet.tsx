import { useMemo, useState } from 'react'
import { useFrappeGetCall } from 'frappe-react-sdk'
import { Search, X } from 'lucide-react'
import { API, formatPowFetchError } from '@/lib/api'
import type { DropdownItem } from '@/types'

export interface PickedItem {
	item_code: string
	item_name: string
	uom: string
	uoms: string[]
	qty: string
}

interface Props {
	title: string
	hint?: string
	powProfileName: string
	/** Endpoint that lists the items to choose from. */
	itemsApi?: string
	initial?: PickedItem | null
	defaultQty?: string
	preferUom?: string
	exclude?: string
	onPick: (item: PickedItem) => void
	onRemove?: () => void
	onClose: () => void
}

/** Choose an item, its unit and a quantity. */
export default function ItemPickerSheet({ title, hint, powProfileName, itemsApi = API.getDispatchItems, initial, defaultQty = '', preferUom, exclude, onPick, onRemove, onClose }: Props) {
	const [query, setQuery] = useState('')
	const [code, setCode] = useState(initial?.item_code ?? '')
	const [qty, setQty] = useState(initial?.qty ?? defaultQty)
	const [uom, setUom] = useState(initial?.uom ?? '')

	const { data, error, isLoading } = useFrappeGetCall<{ message: DropdownItem[] }>(itemsApi, { pow_profile: powProfileName })
	const { data: uomData } = useFrappeGetCall<{ message: { uoms: string[]; stock_uom: string } }>(
		API.getItemUoms, code ? { item_code: code } : undefined, code ? undefined : null,
	)
	const items = useMemo(() => data?.message ?? [], [data])
	const item = items.find(i => i.item_code === code)
	const uoms = uomData?.message?.uoms ?? []
	const chosenUom = uoms.includes(uom) ? uom : (preferUom && uoms.includes(preferUom) ? preferUom : uomData?.message?.stock_uom ?? '')

	const found = useMemo(() => {
		const words = query.toLowerCase().split(/\s+/).filter(Boolean)
		return items
			.filter(i => i.item_code !== exclude)
			.filter(i => { const text = `${i.item_code} ${i.item_name}`.toLowerCase(); return words.every(w => text.includes(w)) })
			.slice(0, 60)
	}, [items, query, exclude])

	const amount = parseFloat(qty)
	const missing = !code ? 'Choose an item first' : !chosenUom ? 'Loading units…' : !(amount > 0) ? 'Enter the quantity' : ''

	return (
		<div className="fixed inset-0 z-[60] bg-black/50 flex items-end sm:items-center justify-center sm:p-4 animate-fade-in" onClick={onClose}>
			<div role="dialog" aria-label={title} className="bg-white dark:bg-slate-900 w-full sm:max-w-lg rounded-t-xl sm:rounded-xl flex flex-col max-h-[88dvh]" onClick={e => e.stopPropagation()}>
				<div className="flex items-start gap-2 px-4 pt-3 pb-2">
					<div className="flex-1 min-w-0">
						<h3 className="text-sm font-bold text-slate-900 dark:text-white">{title}</h3>
						{hint && <p className="text-xs text-slate-600 dark:text-slate-300">{hint}</p>}
					</div>
					<button type="button" aria-label="Close" onClick={onClose} className="w-11 h-11 -mr-2 -mt-1 flex items-center justify-center text-slate-500 touch-manipulation"><X className="w-5 h-5" /></button>
				</div>

				{!code ? (
					<>
						<div className="px-4 pb-2 relative">
							<Search className="absolute left-7 top-1/2 -translate-y-[60%] w-4 h-4 text-slate-400" />
							<input autoFocus value={query} onChange={e => setQuery(e.target.value)} placeholder="Item name or code" className="w-full h-12 pl-10 pr-3 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-base text-slate-900 dark:text-white" />
						</div>
						<div className="flex-1 overflow-y-auto border-t border-slate-200 dark:border-slate-700 min-h-[40dvh]">
							{error && <p className="p-4 text-sm text-red-700">{formatPowFetchError(error, 'Could not load the items')}</p>}
							{isLoading && <p className="p-4 text-sm text-slate-500">Loading items…</p>}
							{!isLoading && !error && found.length === 0 && <p className="p-4 text-sm text-slate-500">No item found.</p>}
							{found.map(i => (
								<button key={i.item_code} type="button" onClick={() => setCode(i.item_code)} className="w-full min-h-[52px] px-4 py-2 flex items-center gap-3 text-left border-b border-slate-100 dark:border-slate-800 active:bg-slate-100 dark:active:bg-slate-800 touch-manipulation">
									<span className="flex-1 min-w-0">
										<span className="block text-sm font-semibold text-slate-900 dark:text-white">{i.item_name}</span>
										{i.item_name !== i.item_code && <span className="block text-xs text-slate-500">{i.item_code}</span>}
									</span>
									{i.stock_qty !== undefined && <span className={`text-xs tabular-nums shrink-0 ${i.stock_qty > 0 ? 'text-emerald-700 dark:text-emerald-400 font-semibold' : 'text-slate-400'}`}>
										{i.stock_qty > 0 ? `${i.stock_qty} ${i.stock_uom}` : 'no stock'}
									</span>}
								</button>
							))}
						</div>
					</>
				) : (
					<div className="px-4 pb-4 space-y-3">
						<div className="flex items-center gap-2 rounded-lg bg-slate-100 dark:bg-slate-800 px-3 py-2">
							<span className="flex-1 min-w-0 text-sm font-semibold text-slate-900 dark:text-white">{item?.item_name ?? initial?.item_name ?? code}</span>
							<button type="button" onClick={() => { setCode(''); setUom('') }} className="h-11 px-2 text-sm font-semibold text-blue-700 dark:text-blue-400 touch-manipulation">Other item</button>
						</div>
						<div className="flex gap-2">
							<label className="flex-1 text-xs text-slate-600 dark:text-slate-300">Quantity
								<input inputMode="decimal" value={qty} onFocus={e => e.target.select()} onChange={e => setQty(e.target.value.replace(',', '.').replace(/[^0-9.]/g, ''))} className="mt-1 w-full h-12 px-3 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-lg font-bold tabular-nums text-slate-900 dark:text-white" />
							</label>
							<label className="w-32 text-xs text-slate-600 dark:text-slate-300">Unit
								<select value={chosenUom} onChange={e => setUom(e.target.value)} className="mt-1 w-full h-12 px-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-base text-slate-900 dark:text-white">
									{uoms.map(u => <option key={u}>{u}</option>)}
								</select>
							</label>
						</div>
						<div className="flex gap-2">
							{onRemove && initial && (
								<button type="button" onClick={onRemove} className="h-12 px-4 rounded-lg border border-red-300 text-red-700 dark:text-red-400 text-sm font-semibold touch-manipulation">Remove</button>
							)}
							<button type="button" disabled={!!missing} onClick={() => onPick({ item_code: code, item_name: item?.item_name ?? initial?.item_name ?? code, uom: chosenUom, uoms, qty: String(amount) })} className="flex-1 h-12 rounded-lg bg-blue-700 disabled:bg-slate-300 dark:disabled:bg-slate-700 disabled:text-slate-600 dark:disabled:text-slate-300 text-white text-sm font-bold touch-manipulation">
								{missing || 'Use this item'}
							</button>
						</div>
					</div>
				)}
			</div>
		</div>
	)
}
