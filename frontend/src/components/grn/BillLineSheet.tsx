import { useState } from 'react'
import { useFrappePostCall } from 'frappe-react-sdk'
import { Check, X } from 'lucide-react'
import { API, formatPowFetchError, unwrap } from '@/lib/api'
import { safeUuid } from '@/lib/utils'
import ItemPickerSheet from '@/components/shared/ItemPickerSheet'
import { INPUT, TextField } from '@/components/shared/FloorScreen'

export interface Candidate {
	item_code: string
	item_name: string
	uom: string
	po_detail: string | null
	purchase_order: string | null
	pending: number
	/** Our units in one unit of the bill; null when the person has to say. */
	factor: number | null
	why: string[]
}

/** One line as printed on the supplier's bill, and what it is for us. */
export interface BillLine {
	id: string
	name: string
	part_no: string
	qty: string
	uom: string
	rate: string
	hsn: string
	damaged: string
	pick: Candidate | null
	factor: string
	matched_by: string
	/** What was found for a line read from a photo, until a person has looked at it. */
	answer?: Answer
}

export type Answer = { status: 'matched' | 'choose' | 'none'; by: string; candidates: Candidate[] }

export const newBillLine = (): BillLine => ({ id: safeUuid(), name: '', part_no: '', qty: '', uom: '', rate: '', hsn: '', damaged: '', pick: null, factor: '1', matched_by: '' })

interface Props {
	powProfileName: string
	supplier: string
	initial: BillLine
	canReject: boolean
	onSave: (line: BillLine) => void
	onRemove?: () => void
	onClose: () => void
}

/** Type a line of the bill, see which of our items it can be, and confirm it. */
export default function BillLineSheet({ powProfileName, supplier, initial, canReject, onSave, onRemove, onClose }: Props) {
	const [line, setLine] = useState(initial)
	const [answer, setAnswer] = useState<Answer | null>(initial.answer ?? null)
	const [picking, setPicking] = useState(false)
	const [busy, setBusy] = useState(false)
	const [problem, setProblem] = useState('')
	const { call } = useFrappePostCall<{ message: Answer }>(API.matchBillLine)
	const set = (part: Partial<BillLine>) => setLine(prev => ({ ...prev, ...part }))

	const choose = (pick: Candidate | null, by: string) =>
		set({ pick, matched_by: pick ? by : '', factor: pick ? (pick.factor == null ? '' : String(pick.factor)) : '1' })

	const find = async () => {
		setBusy(true)
		setProblem('')
		try {
			const res = unwrap<Answer>(await call({
				pow_profile: powProfileName, supplier, bill_name: line.name, part_no: line.part_no || undefined,
				qty: line.qty || undefined, uom: line.uom || undefined, rate: line.rate || undefined, hsn: line.hsn || undefined,
			}))
			setAnswer(res)
			if (res.status === 'matched') choose(res.candidates[0], res.by)
			else choose(null, '')
		} catch (err) {
			setProblem(formatPowFetchError(err, 'Could not look for the item'))
		} finally {
			setBusy(false)
		}
	}

	const asking = !!line.pick && !!line.uom && line.uom.trim().toLowerCase() !== line.pick.uom.toLowerCase()
	const ours = (parseFloat(line.qty) || 0) * (parseFloat(line.factor) || 0)
	const missing = !line.name.trim() ? 'Enter the name on the bill' : !(parseFloat(line.qty) > 0) ? 'Enter the quantity' : line.pick && !(parseFloat(line.factor) > 0) ? 'Enter the conversion' : ''
	const showResult = answer || line.pick

	if (picking) return (
		<ItemPickerSheet title="Which of our items is it?" hint={line.name} powProfileName={powProfileName} itemsApi={API.getGrnItems} defaultQty={line.qty}
			onPick={item => { choose({ item_code: item.item_code, item_name: item.item_name, uom: item.uom, po_detail: null, purchase_order: null, pending: 0, factor: line.uom && line.uom.trim().toLowerCase() !== item.uom.toLowerCase() ? null : 1, why: [] }, 'Chosen by hand'); setPicking(false) }}
			onClose={() => setPicking(false)} />
	)

	return (
		<div className="fixed inset-0 z-[60] bg-black/50 flex items-end sm:items-center justify-center sm:p-4 animate-fade-in" onClick={onClose}>
			<div role="dialog" aria-label="Item on the bill" className="bg-white dark:bg-slate-900 w-full sm:max-w-lg rounded-t-xl sm:rounded-xl flex flex-col max-h-[92dvh]" onClick={e => e.stopPropagation()}>
				<div className="flex items-center px-4 pt-2">
					<h3 className="flex-1 text-sm font-bold text-slate-900 dark:text-white">Item on the bill</h3>
					<button type="button" aria-label="Close" onClick={onClose} className="w-11 h-11 -mr-2 flex items-center justify-center text-slate-500 touch-manipulation"><X className="w-5 h-5" /></button>
				</div>
				<div className="flex-1 overflow-y-auto px-4 pb-3 space-y-3">
					<TextField label="Name as printed on the bill" value={line.name} onChange={name => { set({ name, pick: null }); setAnswer(null) }} />
					<div className="grid grid-cols-2 gap-2">
						<TextField label="Quantity received" numeric value={line.qty} onChange={qty => set({ qty })} />
						<TextField label="Unit on the bill" value={line.uom} placeholder="Pcs, Box, Ctn…" onChange={uom => { set({ uom, pick: null }); setAnswer(null) }} />
						<TextField label="Rate, if printed" numeric value={line.rate} onChange={rate => set({ rate })} />
						<TextField label="HSN, if printed" numeric value={line.hsn} onChange={hsn => set({ hsn })} />
					</div>
					<TextField label="Part number or barcode, if there is one" value={line.part_no} onChange={part_no => { set({ part_no, pick: null }); setAnswer(null) }} />
					{problem && <p role="alert" className="text-sm text-red-700 dark:text-red-400">{problem}</p>}

					{showResult && (
						<div className="space-y-2">
							<p className="text-sm font-semibold text-slate-900 dark:text-white">
								{line.pick && !answer ? 'Our item' : answer?.status === 'matched' ? `Found (${answer.by.toLowerCase()})` : answer?.candidates.length ? 'Which one is it?' : 'No item found for this name'}
							</p>
							{(answer?.candidates.length ? [...answer.candidates, ...(line.pick && !answer.candidates.includes(line.pick) ? [line.pick] : [])] : line.pick ? [line.pick] : []).map(c => {
								const on = line.pick?.item_code === c.item_code && line.pick?.po_detail === c.po_detail
								return (
									<button key={`${c.item_code}-${c.po_detail}`} type="button" role="radio" aria-checked={on} onClick={() => choose(c, c.why.length ? 'Chosen from the order' : answer?.by || line.matched_by)}
										className={`w-full min-h-[56px] rounded-lg border-2 px-3 py-2 text-left touch-manipulation ${on ? 'border-blue-700 bg-blue-50 dark:bg-blue-950/40' : 'border-slate-300 dark:border-slate-600'}`}>
										<span className="flex items-center gap-1 text-sm font-bold text-slate-900 dark:text-white">{on && <Check className="w-4 h-4 text-blue-700 shrink-0" />}{c.item_name}</span>
										<span className="block text-xs text-slate-600 dark:text-slate-300">
											{c.po_detail ? `${c.pending} ${c.uom} pending on ${c.purchase_order}` : 'Not on an open order'}{c.why.length > 0 && ` · ${c.why.join(', ')}`}
										</span>
									</button>
								)
							})}
							{answer && (
								<div className="grid grid-cols-2 gap-2">
									<button type="button" onClick={() => setPicking(true)} className="min-h-[44px] rounded-lg border border-slate-300 dark:border-slate-600 text-sm font-semibold text-slate-800 dark:text-slate-100 touch-manipulation">Search our items</button>
									<button type="button" role="radio" aria-checked={!line.pick} onClick={() => choose(null, '')} className={`min-h-[44px] rounded-lg border-2 text-sm font-semibold touch-manipulation ${line.pick ? 'border-slate-300 dark:border-slate-600 text-slate-800 dark:text-slate-100' : 'border-amber-600 bg-amber-50 text-amber-900'}`}>I don't know</button>
								</div>
							)}
						</div>
					)}
					{asking && line.pick && (
						<label className="block text-sm font-semibold text-slate-900 dark:text-white">1 {line.uom} is how many {line.pick.uom}?
							<input inputMode="decimal" value={line.factor} onFocus={e => e.target.select()} onChange={e => set({ factor: e.target.value.replace(/[^0-9.]/g, '') })} className={`mt-1 ${INPUT}`} />
							{ours > 0 && <span className="text-xs font-medium text-slate-600 dark:text-slate-300">{line.qty} {line.uom} = {+ours.toFixed(3)} {line.pick.uom}</span>}
						</label>
					)}
					{line.pick && canReject && <TextField label={`Of these damaged, in ${line.pick.uom}`} numeric value={line.damaged} onChange={damaged => set({ damaged })} />}
				</div>
				<div className="flex gap-2 px-4 pt-2 pb-[max(0.75rem,env(safe-area-inset-bottom))] border-t border-slate-200 dark:border-slate-700">
					{onRemove && <button type="button" onClick={onRemove} className="h-12 px-4 rounded-lg border border-red-300 text-red-700 dark:text-red-400 text-sm font-semibold touch-manipulation">Remove</button>}
					{showResult ? (
						<button type="button" disabled={!!missing} onClick={() => onSave({ ...line, answer: undefined })} className="flex-1 h-12 rounded-lg bg-blue-700 disabled:bg-slate-300 dark:disabled:bg-slate-700 disabled:text-slate-600 text-white text-sm font-bold touch-manipulation">{missing || (line.pick ? 'Use this item' : 'Leave it to accounts')}</button>
					) : (
						<button type="button" disabled={!!missing || busy} onClick={find} className="flex-1 h-12 rounded-lg bg-blue-700 disabled:bg-slate-300 dark:disabled:bg-slate-700 disabled:text-slate-600 text-white text-sm font-bold touch-manipulation">{busy ? 'Looking…' : missing || 'Find our item'}</button>
					)}
				</div>
			</div>
		</div>
	)
}
