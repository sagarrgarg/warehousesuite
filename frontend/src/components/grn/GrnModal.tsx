import { memo, useCallback, useDeferredValue, useMemo, useState } from 'react'
import { useFrappeGetCall } from 'frappe-react-sdk'
import { ChevronRight, PackageCheck, Plus, Search, X } from 'lucide-react'
import { API, formatPowFetchError, unwrap } from '@/lib/api'
import { useSaveOnce } from '@/hooks/useSaveOnce'
import { useOpenScreen } from '@/hooks/useOpenScreen'
import { listDrafts, useDraft } from '@/hooks/useDraft'
import { DoneScreen, INPUT, ScreenHeader, SCREEN, TextField } from '@/components/shared/FloorScreen'
import PhotoInput from '@/components/shared/PhotoInput'
import PhotoReader from '@/components/shared/PhotoReader'
import BillLineSheet, { newBillLine, type Answer, type BillLine } from './BillLineSheet'
import type { ProfileWarehouses } from '@/types'

interface SupplierRow { name: string; supplier_name: string; orders: number; lines: number }
interface Recent { name: string; supplier_name: string; bill_no: string; purchase_receipt: string | null; not_matched: number; docstatus: 0 | 1 | 2 }
interface OrderLine {
	po_detail: string; purchase_order: string; idx: number; item_code: string; item_name: string; uom: string
	ordered: number; received: number; waiting: number; pending: number; warehouse: string; whole: 0 | 1
}
interface SupplierData {
	supplier: string; supplier_name: string; lines: OrderLine[]; can_reject: boolean
	bill_photo_required: boolean; eway_threshold: number; by_hand: boolean; photo_reading?: boolean
}
interface ReadLine { name: string; part_no: string; qty: number; uom: string; rate: number; hsn: string; match?: Answer }
interface ReadBill { no?: string; date?: string; total?: number; vehicle_no?: string; lines?: ReadLine[] }
interface Entry { received: string; damaged: string; seen: number }
interface Draft {
	entries: Record<string, Entry>
	billLines: BillLine[]
	warehouse: string
	vehicle_no: string
	bill: { no: string; date: string; total: string; file: string }
	eway: { no: string; date: string; file: string; by_hand: boolean }
}
const EMPTY: Draft = {
	entries: {}, billLines: [], warehouse: '', vehicle_no: '',
	bill: { no: '', date: '', total: '', file: '' }, eway: { no: '', date: '', file: '', by_hand: false },
}
/** A sure match is taken over; anything else stays open until a person has chosen. */
const fromPhoto = (l: ReadLine): BillLine => {
	const pick = l.match?.status === 'matched' && l.match.candidates[0].factor != null ? l.match.candidates[0] : null
	return {
		...newBillLine(), name: l.name, part_no: l.part_no, qty: l.qty ? String(l.qty) : '', uom: l.uom, rate: l.rate ? String(l.rate) : '', hsn: l.hsn,
		pick, factor: pick ? String(pick.factor) : '1', matched_by: pick ? l.match!.by : '', answer: pick ? undefined : l.match,
	}
}
const num = (v: string) => parseFloat(v) || 0
const today = () => { const d = new Date(); return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10) }
const draftKey = (profile: string, supplier: string) => `grn:${profile}:${supplier}`

interface Props { onClose: () => void; powProfileName: string; warehouses: ProfileWarehouses }

export default function GrnModal({ onClose, powProfileName, warehouses }: Props) {
	const [supplier, setSupplier] = useOpenScreen('grn')
	const [saved, setSaved] = useState<{ text: string; note?: string } | null>(null)
	if (saved) return <DoneScreen {...saved} nextLabel="Receive the next delivery" onNext={() => setSaved(null)} onClose={onClose} />
	return supplier
		? <Receive key={supplier} supplier={supplier} powProfileName={powProfileName} warehouses={warehouses} onBack={() => setSupplier(null)} onSaved={s => { setSaved(s); setSupplier(null) }} />
		: <SupplierList powProfileName={powProfileName} onOpen={setSupplier} onClose={onClose} />
}

function SupplierList({ powProfileName, onOpen, onClose }: { powProfileName: string; onOpen: (s: string) => void; onClose: () => void }) {
	const [query, setQuery] = useState('')
	const txt = useDeferredValue(query.trim())
	const { data, error, isLoading } = useFrappeGetCall<{ message: { suppliers: SupplierRow[]; recent: Recent[] } }>(
		API.getGrnSuppliers, { pow_profile: powProfileName, txt: txt.length > 1 ? txt : undefined }, undefined, { revalidateOnMount: true, keepPreviousData: true },
	)
	const started = useMemo(() => new Set(listDrafts(`grn:${powProfileName}:`).map(k => k.split(':').slice(2).join(':'))), [powProfileName])
	const suppliers = data?.message?.suppliers ?? []
	const recent = data?.message?.recent ?? []
	return (
		<div className={SCREEN}>
			<ScreenHeader title="GRN" sub="Who sent the goods?" onBack={onClose} />
			<div className="shrink-0 px-3 py-2 relative">
				<Search className="absolute left-6 top-1/2 -translate-y-1/2 w-4 h-4 text-slate-400" />
				<input value={query} onChange={e => setQuery(e.target.value)} placeholder="Any supplier, also without an order" className="w-full max-w-3xl h-12 pl-10 pr-3 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-base text-slate-900 dark:text-white" />
			</div>
			<div className="flex-1 overflow-y-auto px-3 pb-6">
				<div className="max-w-3xl">
					{error && <p role="alert" className="text-sm text-red-700 dark:text-red-400">{formatPowFetchError(error, 'Could not load the suppliers')}</p>}
					{isLoading && <p className="text-sm text-slate-500">Loading suppliers…</p>}
					{!isLoading && !error && suppliers.length === 0 && <p className="text-sm text-slate-600 dark:text-slate-300">{txt ? 'No supplier found.' : 'No open Purchase Order for your warehouses. Search the supplier above to receive without an order.'}</p>}
					{suppliers.map(s => (
						<button key={s.name} type="button" onClick={() => onOpen(s.name)} className="w-full min-h-[56px] py-2 flex items-center gap-2 text-left border-b border-slate-200 dark:border-slate-800 active:bg-slate-100 dark:active:bg-slate-800 touch-manipulation">
							<span className="flex-1 min-w-0">
								<span className="block text-sm font-semibold text-slate-900 dark:text-white">{s.supplier_name}</span>
								<span className="block text-xs text-slate-600 dark:text-slate-400">{s.lines ? `${s.lines} ${s.lines === 1 ? 'item' : 'items'} pending on ${s.orders} ${s.orders === 1 ? 'order' : 'orders'}` : 'No open order'}</span>
							</span>
							{started.has(s.name) && <span className="text-xs font-semibold px-2 py-1 rounded bg-amber-100 text-amber-900">Started</span>}
							<ChevronRight className="w-5 h-5 text-slate-400 shrink-0" />
						</button>
					))}
					{recent.length > 0 && !txt && (
						<section className="pt-4">
							<h3 className="pb-1 text-xs font-semibold text-slate-600 dark:text-slate-400">Received in the last 7 days</h3>
							{recent.map(r => (
								<p key={r.name} className="py-1.5 text-sm text-slate-800 dark:text-slate-200 border-t border-slate-200 dark:border-slate-800">
									{r.supplier_name} · bill {r.bill_no} <span className="text-xs text-slate-500">{r.purchase_receipt ?? r.name} · {['with accounts', 'submitted', 'cancelled'][r.docstatus]}{r.not_matched > 0 && `, ${r.not_matched} not matched`}</span>
								</p>
							))}
						</section>
					)}
				</div>
			</div>
		</div>
	)
}

interface RowProps { line: OrderLine; entry?: Entry; fromBill: number; canReject: boolean; onEntry: (line: OrderLine, part: Partial<Entry>) => void }

const Row = memo(function Row({ line, entry, fromBill, canReject, onEntry }: RowProps) {
	const [damage, setDamage] = useState(!!entry?.damaged)
	const total = num(entry?.received ?? '') + fromBill
	const diff = +(total - line.pending).toFixed(3)
	const stale = entry && Math.abs(entry.seen - line.pending) > 0.0005
	const clean = (v: string) => line.whole ? v.replace(/[^0-9]/g, '') : v.replace(',', '.').replace(/[^0-9.]/g, '')
	const tone = !total ? 'border-l-transparent' : diff < 0 ? 'border-l-amber-500 bg-amber-50/70 dark:bg-amber-950/20' : diff > 0 ? 'border-l-blue-500 bg-blue-50/70 dark:bg-blue-950/20' : 'border-l-emerald-600 bg-emerald-50/70 dark:bg-emerald-950/20'
	return (
		<div data-line={line.item_code} className={`border-l-4 ${tone} px-3 py-2 border-b border-b-slate-200 dark:border-b-slate-800 [content-visibility:auto] [contain-intrinsic-size:auto_72px]`}>
			<div className="flex items-center gap-2">
				<div className="flex-1 min-w-0">
					<p className="text-sm font-semibold leading-snug text-slate-900 dark:text-white">{line.item_name}</p>
					<p className="text-xs text-slate-600 dark:text-slate-400 tabular-nums">
						Pending <b className="text-slate-900 dark:text-slate-100">{line.pending} {line.uom}</b>
						{line.ordered !== line.pending && <> of {line.ordered}</>}{line.waiting > 0 && <> · {line.waiting} with accounts</>}
					</p>
				</div>
				<button type="button" disabled={!canReject} onClick={() => { setDamage(d => !d); if (damage) onEntry(line, { damaged: '' }) }} title={canReject ? 'Damaged' : 'The office has to set a warehouse for damaged goods first'}
					className="h-12 px-2 rounded-lg text-xs font-semibold border border-slate-300 dark:border-slate-600 text-slate-600 dark:text-slate-300 disabled:opacity-40 touch-manipulation">Damage</button>
				<button type="button" onClick={() => onEntry(line, { received: String(line.pending) })} aria-label={`All of ${line.item_name}`} className="h-12 min-w-[44px] rounded-lg text-xs font-semibold border border-slate-300 dark:border-slate-600 text-slate-600 dark:text-slate-300 touch-manipulation">All</button>
				<input inputMode={line.whole ? 'numeric' : 'decimal'} aria-label={`Received ${line.item_name}`} value={entry?.received ?? ''} onFocus={e => e.target.select()} onChange={e => onEntry(line, { received: clean(e.target.value) })}
					className="w-20 h-12 rounded-lg border-2 border-slate-300 dark:border-slate-600 focus:border-blue-600 bg-white dark:bg-slate-800 text-center text-lg font-bold tabular-nums text-slate-900 dark:text-white outline-none" />
			</div>
			{damage && (
				<label className="mt-2 flex items-center justify-end gap-2 text-sm font-semibold text-red-800 dark:text-red-300">Of these damaged
					<input inputMode="decimal" aria-label={`Damaged ${line.item_name}`} value={entry?.damaged ?? ''} onChange={e => onEntry(line, { damaged: clean(e.target.value) })} className="w-20 h-12 rounded-lg border-2 border-red-300 bg-white dark:bg-slate-800 text-center text-lg font-bold tabular-nums text-slate-900 dark:text-white outline-none" />
				</label>
			)}
			{(fromBill > 0 || (total > 0 && diff !== 0) || stale) && (
				<p className="mt-1 text-xs font-semibold text-slate-800 dark:text-slate-200 tabular-nums">
					{fromBill > 0 && `${fromBill} ${line.uom} from the bill lines above. `}{total > 0 && diff !== 0 && `${Math.abs(diff)} ${line.uom} ${diff > 0 ? 'more than ordered' : 'short'}`}
					{stale && <span className="text-red-700 dark:text-red-400"> Pending was {entry!.seen} when you entered this.</span>}
				</p>
			)}
		</div>
	)
})

function Receive({ supplier, powProfileName, warehouses, onBack, onSaved }: { supplier: string; powProfileName: string; warehouses: ProfileWarehouses; onBack: () => void; onSaved: (s: { text: string; note?: string }) => void }) {
	const { data, error, isLoading, mutate } = useFrappeGetCall<{ message: SupplierData }>(
		API.getGrnSupplier, { pow_profile: powProfileName, supplier }, undefined, { revalidateOnFocus: false, revalidateOnMount: true },
	)
	const info = data?.message
	const [draft, setDraft, dropDraft] = useDraft<Draft>(draftKey(powProfileName, supplier), EMPTY)
	const { call: save } = useSaveOnce(API.createGrn)
	const [query, setQuery] = useState('')
	const [orderFilter, setOrderFilter] = useState('')
	const [sheet, setSheet] = useState<BillLine | null>(null)
	const [step, setStep] = useState<'items' | 'bill'>('items')
	const [saving, setSaving] = useState(false)
	const [problem, setProblem] = useState('')
	const [ewayAsked, setEwayAsked] = useState(false)
	const [duplicate, setDuplicate] = useState(false)

	const lines = useMemo(() => info?.lines ?? [], [info])
	const orders = useMemo(() => [...new Set(lines.map(l => l.purchase_order))], [lines])
	const visible = useMemo(() => {
		const words = query.toLowerCase().split(/\s+/).filter(Boolean)
		return lines.filter(l => (!orderFilter || l.purchase_order === orderFilter) && words.every(w => `${l.item_name} ${l.item_code}`.toLowerCase().includes(w)))
	}, [lines, query, orderFilter])
	const fromBill = useMemo(() => {
		const sums: Record<string, number> = {}
		for (const b of draft.billLines) if (b.pick?.po_detail) sums[b.pick.po_detail] = +((sums[b.pick.po_detail] ?? 0) + num(b.qty) * num(b.factor)).toFixed(3)
		return sums
	}, [draft.billLines])

	const onEntry = useCallback((line: OrderLine, part: Partial<Entry>) => setDraft(prev => {
		const entries = { ...prev.entries }
		const next = { ...(entries[line.po_detail] ?? { received: '', damaged: '' }), ...part, seen: line.pending }
		if (next.received || next.damaged) entries[line.po_detail] = next
		else delete entries[line.po_detail]
		return { ...prev, entries }
	}), [setDraft])

	const received = lines.filter(l => num(draft.entries[l.po_detail]?.received ?? '') > 0 || fromBill[l.po_detail] > 0).length
	const loose = draft.billLines.filter(b => b.pick && !b.pick.po_detail).length
	const unknown = draft.billLines.filter(b => !b.pick).length
	const summary = [`${received} of ${lines.length} ordered items received`, loose && `${loose} not on order`, unknown && `${unknown} not matched`].filter(Boolean).join(' · ')
	const nothing = !received && !draft.billLines.length

	const sources = warehouses.source_warehouses
	const warehouse = draft.warehouse || lines[0]?.warehouse || sources[0]?.warehouse || ''
	const setBill = (part: Partial<Draft['bill']>) => { setDuplicate(false); setProblem(''); setDraft(p => ({ ...p, bill: { ...p.bill, ...part } })) }
	const setEway = (part: Partial<Draft['eway']>) => { setProblem(''); setDraft(p => ({ ...p, eway: { ...p.eway, ...part } })) }
	const ewayNeeded = !draft.eway.by_hand && (ewayAsked || (!!info?.eway_threshold && num(draft.bill.total) >= info.eway_threshold))
	const missing = !draft.bill.no.trim() ? 'Enter the bill number' : !draft.bill.date ? 'Enter the bill date' : !(num(draft.bill.total) > 0) ? 'Enter the bill total' : info?.bill_photo_required && !draft.bill.file ? 'Add a photo of the bill' : ''

	const useBill = (found: ReadBill) => setDraft(p => ({
		...p,
		vehicle_no: found.vehicle_no ?? p.vehicle_no,
		bill: { ...p.bill, no: found.no ?? p.bill.no, date: found.date ?? p.bill.date, total: found.total ? String(found.total) : p.bill.total },
		billLines: [...p.billLines, ...(found.lines ?? []).map(fromPhoto)],
	}))
	const noQty = draft.billLines.find(b => !(num(b.qty) > 0))

	const submit = async () => {
		if (saving || !info) return
		setSaving(true)
		setProblem('')
		try {
			const entries = [
				...lines.filter(l => num(draft.entries[l.po_detail]?.received ?? '') > 0).map(l => ({ po_detail: l.po_detail, pending: l.pending, received: num(draft.entries[l.po_detail].received), damaged: num(draft.entries[l.po_detail].damaged) })),
				...draft.billLines.map(b => ({
					...(b.pick?.po_detail ? { po_detail: b.pick.po_detail, pending: b.pick.pending } : b.pick ? { item_code: b.pick.item_code, uom: b.pick.uom } : {}),
					bill_name: b.name, bill_part_no: b.part_no, bill_qty: num(b.qty), bill_uom: b.uom, bill_factor: b.pick ? num(b.factor) : 1, bill_rate: num(b.rate), bill_hsn: b.hsn, damaged: num(b.damaged), matched_by: b.matched_by,
				})),
			]
			const res = unwrap(await save({
				pow_profile: powProfileName, supplier, warehouse, lines: JSON.stringify(entries),
				bill: JSON.stringify({ ...draft.bill, total: num(draft.bill.total) }), eway: JSON.stringify({ ...draft.eway, by_hand: draft.eway.by_hand ? 1 : 0 }),
				vehicle_no: draft.vehicle_no, duplicate_ok: duplicate ? 1 : 0,
			}))
			if (res?.status === 'success') {
				dropDraft()
				onSaved({ text: `${info.supplier_name} · ${res.purchase_receipt ? `draft ${res.purchase_receipt}` : res.grn}`, note: res.not_matched ? `${res.not_matched} not matched: accounts will choose the item` : undefined })
				return
			}
			setProblem(res?.message || 'Not saved. Please try again.')
			if (res?.status === 'eway_required') setEwayAsked(true)
			if (res?.status === 'duplicate') setDuplicate(true)
			if (res?.status === 'changed') { setStep('items'); await mutate() }
		} catch (err) {
			setProblem(`${formatPowFetchError(err, 'No connection.')} Your entries are kept on this device.`)
		} finally {
			setSaving(false)
		}
	}

	return (
		<div className={SCREEN}>
			<ScreenHeader title={info?.supplier_name ?? 'Loading…'} sub={step === 'items' ? 'What did you receive?' : 'The supplier\'s bill'} onBack={step === 'bill' ? () => setStep('items') : onBack} />
			{problem && (
				<div role="alert" className="shrink-0 px-3 py-2 flex items-start gap-2 bg-red-50 dark:bg-red-950/40 text-sm text-red-800 dark:text-red-300">
					<span className="flex-1">{problem}</span>
					<button type="button" aria-label="Dismiss" onClick={() => setProblem('')} className="w-9 h-9 -my-1 flex items-center justify-center"><X className="w-4 h-4" /></button>
				</div>
			)}
			{step === 'items' ? (
				<>
					{lines.length > 0 && (
						<div className="shrink-0 px-3 py-2 flex gap-2 border-b border-slate-200 dark:border-slate-800">
							<div className="relative flex-1 min-w-0">
								<Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-slate-400" />
								<input value={query} onChange={e => setQuery(e.target.value)} placeholder="Find an item" className="w-full h-11 pl-9 pr-3 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-base text-slate-900 dark:text-white" />
							</div>
							{orders.length > 1 && (
								<select aria-label="Purchase Order" value={orderFilter} onChange={e => setOrderFilter(e.target.value)} className="h-11 max-w-[45%] px-2 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-sm text-slate-900 dark:text-white">
									<option value="">All {orders.length} orders</option>
									{orders.map(o => <option key={o}>{o}</option>)}
								</select>
							)}
						</div>
					)}
					<div className="flex-1 overflow-y-auto overscroll-contain">
						{info?.photo_reading && draft.billLines.length === 0 && (
							<PhotoReader<ReadBill> kind="supplier_bill" label="Read the bill from a photo" className="px-3 py-2" powProfileName={powProfileName} supplier={supplier}
								onStored={file => setBill({ file })} onUse={useBill}
								extra={f => f.lines?.length ? (
									<ul className="border-t border-slate-200 dark:border-slate-700">
										{f.lines.map((l, i) => <li key={i} className="py-1.5 flex gap-3 text-sm border-b border-slate-200 dark:border-slate-700 text-slate-900 dark:text-white"><span className="flex-1">{l.name}</span><b className="tabular-nums whitespace-nowrap">{l.qty || '?'} {l.uom}</b></li>)}
									</ul>
								) : null} />
						)}
						{error && <p role="alert" className="p-3 text-sm text-red-700 dark:text-red-400">{formatPowFetchError(error, 'Could not load the orders')}</p>}
						{isLoading && <p className="p-3 text-sm text-slate-500">Loading the orders…</p>}
						{draft.billLines.map(b => (
							<button key={b.id} type="button" onClick={() => setSheet(b)} className={`w-full text-left border-l-4 px-3 py-2 min-h-[56px] border-b border-b-slate-200 dark:border-b-slate-800 flex items-center gap-2 touch-manipulation ${b.pick ? 'border-l-violet-500 bg-violet-50/70 dark:bg-violet-950/20' : 'border-l-red-500 bg-red-50/70 dark:bg-red-950/20'}`}>
								<span className="flex-1 min-w-0">
									<span className="block text-sm font-semibold text-slate-900 dark:text-white">{b.pick?.item_name ?? b.name}</span>
									<span className="block text-xs text-slate-700 dark:text-slate-300">{b.pick ? `“${b.name}” on the bill${b.pick.po_detail ? '' : ' · not on order'}` : b.answer?.candidates.length ? 'Which item is it? Tap to choose' : 'Not matched, accounts will choose'}</span>
								</span>
								<span className="text-lg font-bold tabular-nums text-slate-900 dark:text-white">{b.pick ? +(num(b.qty) * num(b.factor)).toFixed(3) : b.qty} <span className="text-xs font-semibold">{b.pick?.uom ?? b.uom}</span></span>
							</button>
						))}
						{info && lines.length === 0 && draft.billLines.length === 0 && <p className="p-3 text-sm text-slate-700 dark:text-slate-300">This supplier has no open Purchase Order for your warehouses. Add the items from the bill; accounts will see that there was no order.</p>}
						{visible.map((l, i) => (
							<div key={l.po_detail}>
								{(i === 0 || visible[i - 1].purchase_order !== l.purchase_order) && <div className="sticky top-0 z-10 bg-slate-100 dark:bg-slate-800 px-3 py-1 flex justify-between text-xs font-semibold text-slate-700 dark:text-slate-300"><span>{l.purchase_order}</span><span className="w-20 text-center">Received</span></div>}
								<Row line={l} entry={draft.entries[l.po_detail]} fromBill={fromBill[l.po_detail] ?? 0} canReject={!!info?.can_reject} onEntry={onEntry} />
							</div>
						))}
					</div>
					<footer className="shrink-0 border-t border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-900 px-3 pt-2 pb-[max(0.5rem,env(safe-area-inset-bottom))]">
						<p aria-live="polite" className="text-xs font-semibold text-slate-700 dark:text-slate-200 tabular-nums mb-1.5">{info && summary}</p>
						<div className="flex gap-2">
							<button type="button" disabled={!info} onClick={() => setSheet(newBillLine())} className="h-12 px-3 rounded-lg border border-slate-300 dark:border-slate-600 text-sm font-semibold text-slate-800 dark:text-slate-100 flex items-center gap-1 touch-manipulation"><Plus className="w-4 h-4" /> From the bill</button>
							<button type="button" disabled={nothing || !!noQty} onClick={() => setStep('bill')} className="flex-1 h-12 rounded-lg bg-blue-700 disabled:bg-slate-300 dark:disabled:bg-slate-700 disabled:text-slate-600 dark:disabled:text-slate-300 text-white text-base font-bold touch-manipulation">{nothing ? 'Enter a quantity' : noQty ? 'A quantity is missing' : 'Next: bill'}</button>
						</div>
					</footer>
				</>
			) : (
				<>
					<div className="flex-1 overflow-y-auto p-4">
						<div className="max-w-xl space-y-4">
							<p className="text-sm font-semibold text-slate-900 dark:text-white">{summary}</p>
							<TextField label="Bill number" value={draft.bill.no} onChange={no => setBill({ no })} />
							<div className="grid grid-cols-2 gap-3">
								<TextField label="Bill date" type="date" max={today()} value={draft.bill.date} onChange={date => setBill({ date })} />
								<TextField label="Total with GST, ₹" numeric value={draft.bill.total} onChange={total => setBill({ total })} />
							</div>
							<PhotoInput label="Photo of the bill" value={draft.bill.file} onChange={file => setBill({ file })} />
							{sources.length > 1 && (
								<label className="block text-sm font-semibold text-slate-900 dark:text-white">Goods not on an order go to
									<select value={warehouse} onChange={e => setDraft(p => ({ ...p, warehouse: e.target.value }))} className={`mt-1 ${INPUT}`}>{sources.map(w => <option key={w.warehouse} value={w.warehouse}>{w.warehouse_name}</option>)}</select>
								</label>
							)}
							<fieldset className={`rounded-lg border-2 p-3 space-y-3 ${ewayNeeded ? 'border-red-600' : 'border-slate-200 dark:border-slate-700'}`}>
								<legend className="px-1 text-sm font-bold text-slate-900 dark:text-white">E-way bill {ewayNeeded ? <span className="text-red-700 dark:text-red-400">compulsory</span> : <span className="font-medium text-slate-600 dark:text-slate-400">if there is one</span>}</legend>
								{!draft.eway.by_hand && <>
									{info?.photo_reading && (
										<PhotoReader<{ no?: string; date?: string; vehicle_no?: string }> kind="eway_bill" label="Read the e-way bill from a photo" powProfileName={powProfileName} onStored={file => setEway({ file })}
											onUse={f => setDraft(p => ({ ...p, vehicle_no: f.vehicle_no ?? p.vehicle_no, eway: { ...p.eway, no: f.no ?? p.eway.no, date: f.date ?? p.eway.date } }))} />
									)}
									<div className="grid grid-cols-2 gap-3">
										<TextField label="Number, 12 digits" numeric value={draft.eway.no} onChange={no => setEway({ no })} />
										<TextField label="Date" type="date" value={draft.eway.date} onChange={date => setEway({ date })} />
									</div>
									<PhotoInput label="Photo of the e-way bill" value={draft.eway.file} onChange={file => setEway({ file })} />
								</>}
								{info?.by_hand && (
									<label className="flex items-center gap-3 min-h-[44px] text-sm font-medium text-slate-800 dark:text-slate-200"><input type="checkbox" checked={draft.eway.by_hand} onChange={e => setEway({ by_hand: e.target.checked })} className="w-6 h-6" /> Came by hand or cart, no e-way bill</label>
								)}
							</fieldset>
							<TextField label="Vehicle number" upper value={draft.vehicle_no} onChange={vehicle_no => setDraft(p => ({ ...p, vehicle_no }))} />
							<p className="text-xs text-slate-600 dark:text-slate-400">Goes to accounts as a draft Purchase Receipt. They check it and submit it.</p>
						</div>
					</div>
					<footer className="shrink-0 border-t border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-900 px-3 pt-2 pb-[max(0.5rem,env(safe-area-inset-bottom))]">
						<button type="button" disabled={saving || !!missing} onClick={submit} className="w-full max-w-xl h-14 rounded-lg bg-emerald-700 disabled:bg-slate-300 dark:disabled:bg-slate-700 disabled:text-slate-600 dark:disabled:text-slate-300 text-white text-base font-bold flex items-center justify-center gap-2 touch-manipulation"><PackageCheck className="w-5 h-5" /> {saving ? 'Saving…' : missing || (duplicate ? 'Save anyway, it is another delivery' : 'Done, goods received')}</button>
					</footer>
				</>
			)}
			{sheet && (
				<BillLineSheet powProfileName={powProfileName} supplier={supplier} initial={sheet} canReject={!!info?.can_reject}
					onSave={line => { setDraft(p => ({ ...p, billLines: p.billLines.some(b => b.id === line.id) ? p.billLines.map(b => b.id === line.id ? line : b) : [...p.billLines, line] })); setSheet(null) }}
					onRemove={draft.billLines.some(b => b.id === sheet.id) ? () => { setDraft(p => ({ ...p, billLines: p.billLines.filter(b => b.id !== sheet.id) })); setSheet(null) } : undefined}
					onClose={() => setSheet(null)} />
			)}
		</div>
	)
}
