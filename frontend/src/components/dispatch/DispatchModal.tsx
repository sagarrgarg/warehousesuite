import { useCallback, useMemo, useState } from 'react'
import { useFrappeGetCall } from 'frappe-react-sdk'
import { ArrowLeft, Check, ChevronRight, Plus, Search, Truck, X } from 'lucide-react'
import { API, formatPowFetchError, unwrap } from '@/lib/api'
import { useSaveOnce } from '@/hooks/useSaveOnce'
import { listDrafts, useDraft } from '@/hooks/useDraft'
import DispatchLine, { kindOf, type Kind, type LineEntry, type OrderLine } from './DispatchLine'
import ItemPickerSheet, { type PickedItem } from './ItemPickerSheet'

interface OpenOrder {
	sales_order: string
	customer: string
	customer_name: string
	transaction_date: string
	delivery_date: string
	po_no: string
	lines: number
	waiting: 0 | 1
}
interface RecentLoad { name: string; customer_name: string; delivery_note: string; vehicle_no: string; docstatus: 0 | 1 | 2 }
interface Order { sales_order: string; customer_name: string; transaction_date: string; lines: OrderLine[]; rest_default: Rest }
type Rest = 'Keep pending' | 'Close the rest'

interface Draft {
	entries: Record<string, LineEntry>
	extras: PickedItem[]
	rest: Rest | null
	vehicle_no: string
	driver_name: string
	lr_no: string
}
const EMPTY: Draft = { entries: {}, extras: [], rest: null, vehicle_no: '', driver_name: '', lr_no: '' }

const day = (d: string) => { const v = new Date(d); return isNaN(v.getTime()) ? d : v.toLocaleDateString('en-IN', { day: 'numeric', month: 'short' }) }
const draftKey = (profile: string, order: string) => `dispatch:${profile}:${order}`

interface Props { onClose: () => void; powProfileName: string }

export default function DispatchModal({ onClose, powProfileName }: Props) {
	const [order, setOrder] = useState<string | null>(null)
	const [saved, setSaved] = useState<{ note: string; customer: string } | null>(null)
	if (saved) return <Done {...saved} onNext={() => { setSaved(null); setOrder(null) }} onClose={onClose} />
	return order
		? <LoadOrder key={order} salesOrder={order} powProfileName={powProfileName} onBack={() => setOrder(null)} onSaved={(note, customer) => setSaved({ note, customer })} />
		: <OrderList powProfileName={powProfileName} onOpen={setOrder} onClose={onClose} />
}

function Header({ title, sub, onBack }: { title: string; sub?: string; onBack: () => void }) {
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

const SCREEN = 'fixed inset-0 z-50 bg-white dark:bg-slate-950 flex flex-col animate-fade-in'

function OrderList({ powProfileName, onOpen, onClose }: { powProfileName: string; onOpen: (order: string) => void; onClose: () => void }) {
	const [query, setQuery] = useState('')
	const { data, error, isLoading } = useFrappeGetCall<{ message: { orders: OpenOrder[]; recent: RecentLoad[] } }>(
		API.getDispatchOrders, { pow_profile: powProfileName }, undefined, { revalidateOnMount: true },
	)
	const started = useMemo(() => new Set(listDrafts(`dispatch:${powProfileName}:`).map(k => k.split(':').slice(2).join(':'))), [powProfileName])

	// One block per party, the party with the oldest order first.
	const parties = useMemo(() => {
		const words = query.toLowerCase().split(/\s+/).filter(Boolean)
		const map = new Map<string, { name: string; orders: OpenOrder[] }>()
		for (const o of data?.message?.orders ?? []) {
			const text = `${o.customer_name} ${o.customer} ${o.sales_order} ${o.po_no}`.toLowerCase()
			if (!words.every(w => text.includes(w))) continue
			if (!map.has(o.customer)) map.set(o.customer, { name: o.customer_name, orders: [] })
			map.get(o.customer)!.orders.push(o)
		}
		return [...map.values()]
	}, [data, query])
	const recent = data?.message?.recent ?? []

	return (
		<div className={SCREEN}>
			<Header title="Dispatch" sub="Choose the party to load" onBack={onClose} />
			<div className="shrink-0 px-3 py-2 relative">
				<Search className="absolute left-6 top-1/2 -translate-y-1/2 w-4 h-4 text-slate-400" />
				<input value={query} onChange={e => setQuery(e.target.value)} placeholder="Party or order number" className="w-full max-w-3xl h-12 pl-10 pr-3 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-base text-slate-900 dark:text-white" />
			</div>
			<div className="flex-1 overflow-y-auto px-3 pb-6">
				<div className="max-w-3xl space-y-3">
					{error && <p className="text-sm text-red-700 dark:text-red-400" role="alert">{formatPowFetchError(error, 'Could not load the orders')}</p>}
					{isLoading && <p className="text-sm text-slate-500">Loading orders…</p>}
					{!isLoading && !error && parties.length === 0 && (
						<p className="text-sm text-slate-600 dark:text-slate-300">{query ? 'No party or order found.' : 'No submitted order is waiting for your warehouses.'}</p>
					)}
					{parties.map(party => (
						<section key={party.orders[0].customer} className="rounded-lg border border-slate-200 dark:border-slate-700 overflow-hidden">
							<h3 className="px-3 py-2 text-sm font-bold bg-slate-100 dark:bg-slate-800 text-slate-900 dark:text-white">{party.name}</h3>
							{party.orders.map(o => (
								<button key={o.sales_order} type="button" disabled={!o.lines} onClick={() => onOpen(o.sales_order)}
									className="w-full min-h-[56px] px-3 py-2 flex items-center gap-2 text-left border-t border-slate-200 dark:border-slate-700 active:bg-slate-100 dark:active:bg-slate-800 disabled:opacity-60 touch-manipulation">
									<span className="flex-1 min-w-0">
										<span className="block text-sm font-semibold text-slate-900 dark:text-white">{o.lines ? `${o.lines} ${o.lines === 1 ? 'item' : 'items'} to load` : 'All loaded, with accounts'}</span>
										<span className="block text-xs text-slate-600 dark:text-slate-400">{o.sales_order} · ordered {day(o.transaction_date)}{o.delivery_date && ` · due ${day(o.delivery_date)}`}{o.lines > 0 && o.waiting ? ' · part with accounts' : ''}</span>
									</span>
									{started.has(o.sales_order) && <span className="text-xs font-semibold px-2 py-1 rounded bg-amber-100 text-amber-900">Started</span>}
									<ChevronRight className="w-5 h-5 text-slate-400 shrink-0" />
								</button>
							))}
						</section>
					))}
					{recent.length > 0 && !query && (
						<section>
							<h3 className="pt-2 pb-1 text-xs font-semibold text-slate-600 dark:text-slate-400">Loaded in the last 7 days</h3>
							{recent.map(r => (
								<p key={r.name} className="py-1.5 text-sm text-slate-800 dark:text-slate-200 border-t border-slate-200 dark:border-slate-800">
									{r.customer_name}{r.vehicle_no && ` · ${r.vehicle_no}`} <span className="text-xs text-slate-500">{r.delivery_note} · {['with accounts', 'submitted', 'cancelled'][r.docstatus]}</span>
								</p>
							))}
						</section>
					)}
				</div>
			</div>
		</div>
	)
}

type Filter = 'all' | 'changed'

function LoadOrder({ salesOrder, powProfileName, onBack, onSaved }: { salesOrder: string; powProfileName: string; onBack: () => void; onSaved: (note: string, customer: string) => void }) {
	const { data, error, isLoading, mutate } = useFrappeGetCall<{ message: Order }>(
		API.getDispatchOrder, { pow_profile: powProfileName, sales_order: salesOrder }, undefined,
		{ revalidateOnFocus: false, revalidateOnMount: true },
	)
	const order = data?.message
	const [draft, setDraft, dropDraft] = useDraft<Draft>(draftKey(powProfileName, salesOrder), EMPTY)
	const { call: save } = useSaveOnce(API.createDispatch)

	const [query, setQuery] = useState('')
	const [filter, setFilter] = useState<Filter>('all')
	const [picker, setPicker] = useState<{ line: OrderLine } | { extra: number } | null>(null)
	const [finishing, setFinishing] = useState(false)
	const [saving, setSaving] = useState(false)
	const [problem, setProblem] = useState('')

	const lines = useMemo(() => (order?.lines ?? []).filter(l => l.pending > 0), [order])
	const counts = useMemo(() => {
		const c: Record<Kind, number> = { 'As ordered': 0, Less: 0, More: 0, Changed: 0, 'Not loaded': 0 }
		for (const l of lines) c[kindOf(l, draft.entries[l.so_detail])]++
		return c
	}, [lines, draft.entries])
	const changed = lines.length - counts['As ordered']
	const visible = useMemo(() => {
		const words = query.toLowerCase().split(/\s+/).filter(Boolean)
		return lines.filter(l => {
			if (filter === 'changed' && kindOf(l, draft.entries[l.so_detail]) === 'As ordered') return false
			const text = `${l.item_name} ${l.item_code} ${draft.entries[l.so_detail]?.other?.item_name ?? ''}`.toLowerCase()
			return words.every(w => text.includes(w))
		})
	}, [lines, draft.entries, query, filter])

	const setEntry = useCallback((line: OrderLine, next: LineEntry | null) => setDraft(prev => {
		const entries = { ...prev.entries }
		if (next) entries[line.so_detail] = next
		else delete entries[line.so_detail]
		return { ...prev, entries }
	}), [setDraft])

	const onLoaded = useCallback((line: OrderLine, value: string | null) => setDraft(prev => {
		const entries = { ...prev.entries }
		const other = entries[line.so_detail]?.other
		if (value === null || (!other && value !== '' && parseFloat(value) === line.pending)) delete entries[line.so_detail]
		else entries[line.so_detail] = { loaded: value, other, seen: line.pending }
		return { ...prev, entries }
	}), [setDraft])
	const onChangeItem = useCallback((line: OrderLine) => setPicker({ line }), [])

	const rest: Rest = draft.rest ?? order?.rest_default ?? 'Keep pending'
	const nothing = lines.length > 0 && !draft.extras.length && lines.every(l => { const e = draft.entries[l.so_detail]; return e && !e.other && !(parseFloat(e.loaded) > 0) })

	const submit = async () => {
		if (saving || !order) return
		setSaving(true)
		setProblem('')
		try {
			const res = unwrap(await save({
				pow_profile: powProfileName,
				sales_order: salesOrder,
				lines: JSON.stringify(lines.map(l => {
					const e = draft.entries[l.so_detail]
					return {
						so_detail: l.so_detail, pending: l.pending, loaded: e ? parseFloat(e.loaded) || 0 : l.pending,
						...(e?.other ? { other_item: e.other.item_code, other_uom: e.other.uom, other_qty: parseFloat(e.other.qty) } : {}),
					}
				})),
				extras: JSON.stringify(draft.extras.map(x => ({ item_code: x.item_code, uom: x.uom, qty: parseFloat(x.qty) }))),
				rest,
				vehicle_no: draft.vehicle_no,
				driver_name: draft.driver_name,
				lr_no: draft.lr_no,
			}))
			if (res?.status === 'success') {
				dropDraft()
				onSaved(res.delivery_note, order.customer_name)
				return
			}
			setProblem(res?.message || 'Not saved. Please try again.')
			if (res?.status === 'changed') { setFinishing(false); await mutate() }
		} catch (err) {
			setProblem(`${formatPowFetchError(err, 'No connection.')} Your entries are kept on this device.`)
		} finally {
			setSaving(false)
		}
	}

	const summary = [
		`${counts['As ordered']} as ordered`,
		counts.Less && `${counts.Less} less`,
		counts['Not loaded'] && `${counts['Not loaded']} not loaded`,
		counts.More && `${counts.More} more`,
		counts.Changed && `${counts.Changed} changed`,
		draft.extras.length > 0 && `${draft.extras.length} extra`,
	].filter(Boolean).join(' · ')

	return (
		<div className={SCREEN}>
			<Header title={order?.customer_name ?? 'Loading…'} sub={order ? `${order.sales_order} · ordered ${day(order.transaction_date)}` : undefined} onBack={finishing ? () => setFinishing(false) : onBack} />
			{problem && (
				<div role="alert" className="shrink-0 px-3 py-2 flex items-start gap-2 bg-red-50 dark:bg-red-950/40 text-sm text-red-800 dark:text-red-300">
					<span className="flex-1">{problem}</span>
					<button type="button" aria-label="Dismiss" onClick={() => setProblem('')} className="w-9 h-9 -my-1 flex items-center justify-center"><X className="w-4 h-4" /></button>
				</div>
			)}

			{!finishing ? (
				<>
					<div className="shrink-0 px-3 py-2 flex gap-2 border-b border-slate-200 dark:border-slate-800">
						<div className="relative flex-1 min-w-0">
							<Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-slate-400" />
							<input value={query} onChange={e => setQuery(e.target.value)} placeholder="Find an item" className="w-full h-11 pl-9 pr-9 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-base text-slate-900 dark:text-white" />
							{query && <button type="button" aria-label="Clear" onClick={() => setQuery('')} className="absolute right-0 top-0 h-11 w-10 flex items-center justify-center text-slate-500"><X className="w-4 h-4" /></button>}
						</div>
						<button type="button" aria-pressed={filter === 'changed'} onClick={() => setFilter(f => f === 'all' ? 'changed' : 'all')}
							className={`h-11 px-3 rounded-lg border text-sm font-semibold whitespace-nowrap touch-manipulation ${filter === 'changed' ? 'bg-slate-900 border-slate-900 text-white dark:bg-white dark:text-slate-900' : 'border-slate-300 dark:border-slate-600 text-slate-700 dark:text-slate-200'}`}>
							Changed only {changed + draft.extras.length > 0 && <span className="tabular-nums">({changed + draft.extras.length})</span>}
						</button>
					</div>

					<div className="flex-1 overflow-y-auto overscroll-contain">
						{error && <p role="alert" className="p-3 text-sm text-red-700 dark:text-red-400">{formatPowFetchError(error, 'Could not load the order')}</p>}
						{isLoading && <p className="p-3 text-sm text-slate-500">Loading the order…</p>}
						{order && lines.length === 0 && <p className="p-3 text-sm text-slate-700 dark:text-slate-300">Nothing is left to load on this order.</p>}
						{draft.extras.map((x, i) => (
							<button key={`${x.item_code}-${i}`} type="button" onClick={() => setPicker({ extra: i })} className="w-full text-left border-l-4 border-l-emerald-600 bg-emerald-50/70 dark:bg-emerald-950/20 px-3 py-2 min-h-[56px] border-b border-b-slate-200 dark:border-b-slate-800 flex items-center gap-2 touch-manipulation">
								<span className="flex-1 min-w-0"><span className="block text-sm font-semibold text-slate-900 dark:text-white">{x.item_name}</span><span className="block text-xs text-emerald-800 dark:text-emerald-300 font-semibold">Extra item, not ordered</span></span>
								<span className="text-lg font-bold tabular-nums text-slate-900 dark:text-white">{x.qty} <span className="text-xs font-semibold">{x.uom}</span></span>
							</button>
						))}
						{visible.length > 0 && (
							<div aria-hidden className="sticky top-0 z-10 bg-slate-100 dark:bg-slate-800 px-3 py-1 pr-[4.25rem] flex justify-between text-xs font-semibold text-slate-600 dark:text-slate-300"><span>Ordered</span><span className="w-20 text-center mr-2">Loaded</span></div>
						)}
						{visible.map(l => <DispatchLine key={l.so_detail} line={l} entry={draft.entries[l.so_detail]} onLoaded={onLoaded} onChangeItem={onChangeItem} />)}
						{lines.length > 0 && visible.length === 0 && <p className="p-3 text-sm text-slate-600 dark:text-slate-300">{query ? 'No line matches.' : 'Nothing is changed so far. Every line will go as ordered.'}</p>}
					</div>

					<footer className="shrink-0 border-t border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-900 px-3 pt-2 pb-[max(0.5rem,env(safe-area-inset-bottom))]">
						<p aria-live="polite" className="text-xs font-semibold text-slate-700 dark:text-slate-200 tabular-nums mb-1.5">{lines.length > 0 && summary}</p>
						<div className="flex gap-2">
							<button type="button" disabled={!order} onClick={() => setPicker({ extra: -1 })} className="h-12 px-3 rounded-lg border border-slate-300 dark:border-slate-600 text-sm font-semibold text-slate-800 dark:text-slate-100 flex items-center gap-1 touch-manipulation"><Plus className="w-4 h-4" /> Extra item</button>
							<button type="button" disabled={!lines.length || nothing} onClick={() => setFinishing(true)} className="flex-1 h-12 rounded-lg bg-blue-700 disabled:bg-slate-300 dark:disabled:bg-slate-700 disabled:text-slate-600 dark:disabled:text-slate-300 text-white text-base font-bold touch-manipulation">{nothing ? 'Nothing is loaded' : 'Next: truck'}</button>
						</div>
					</footer>
				</>
			) : (
				<>
					<div className="flex-1 overflow-y-auto p-4">
						<div className="max-w-xl space-y-4">
							<p className="text-sm font-semibold text-slate-900 dark:text-white tabular-nums">{summary}</p>
							<Text label="Vehicle number" value={draft.vehicle_no} upper onChange={v => setDraft(p => ({ ...p, vehicle_no: v }))} />
							<Text label="Driver name" value={draft.driver_name} onChange={v => setDraft(p => ({ ...p, driver_name: v }))} />
							<Text label="LR / bilty number, if there is one" value={draft.lr_no} onChange={v => setDraft(p => ({ ...p, lr_no: v }))} />
							<fieldset>
								<legend className="text-sm font-semibold text-slate-900 dark:text-white mb-1.5">What was not loaded</legend>
								<div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
									{([['Keep pending', 'Less loaded stays for the next truck. Changed items do not.'], ['Close the rest', 'Nothing of these items stays pending.']] as const).map(([value, text]) => (
										<button key={value} type="button" role="radio" aria-checked={rest === value} onClick={() => setDraft(p => ({ ...p, rest: value }))}
											className={`min-h-[64px] rounded-lg border-2 px-3 py-2 text-left touch-manipulation ${rest === value ? 'border-blue-700 bg-blue-50 dark:bg-blue-950/40' : 'border-slate-300 dark:border-slate-600'}`}>
											<span className="flex items-center gap-1 text-sm font-bold text-slate-900 dark:text-white">{rest === value && <Check className="w-4 h-4 text-blue-700" />}{value}</span>
											<span className="block text-xs text-slate-600 dark:text-slate-300">{text}</span>
										</button>
									))}
								</div>
							</fieldset>
							{order?.lines[0] && <p className="text-xs text-slate-600 dark:text-slate-400">Goes to accounts as a draft Delivery Note. They check the prices and submit it.</p>}
						</div>
					</div>
					<footer className="shrink-0 border-t border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-900 px-3 pt-2 pb-[max(0.5rem,env(safe-area-inset-bottom))]">
						<button type="button" disabled={saving} onClick={submit} className="w-full max-w-xl h-14 rounded-lg bg-emerald-700 disabled:bg-slate-400 text-white text-base font-bold flex items-center justify-center gap-2 touch-manipulation"><Truck className="w-5 h-5" /> {saving ? 'Saving…' : 'Done, truck is loaded'}</button>
					</footer>
				</>
			)}

			{picker && 'line' in picker && (
				<ItemPickerSheet title="Load a different item" hint={`Instead of ${picker.line.item_name}, ${picker.line.pending} ${picker.line.uom} pending`} powProfileName={powProfileName}
					initial={draft.entries[picker.line.so_detail]?.other} defaultQty={String(picker.line.pending)} preferUom={picker.line.uom} exclude={picker.line.item_code}
					onPick={other => { const had = draft.entries[picker.line.so_detail]; setEntry(picker.line, { loaded: had ? (had.other || parseFloat(had.loaded) < picker.line.pending ? had.loaded : '0') : '0', other, seen: picker.line.pending }); setPicker(null) }}
					onRemove={() => { setEntry(picker.line, null); setPicker(null) }} onClose={() => setPicker(null)} />
			)}
			{picker && 'extra' in picker && (
				<ItemPickerSheet title="Extra item" hint="An item the party did not order" powProfileName={powProfileName} initial={draft.extras[picker.extra]}
					onPick={item => { setDraft(p => ({ ...p, extras: picker.extra < 0 ? [...p.extras, item] : p.extras.map((x, i) => i === picker.extra ? item : x) })); setPicker(null) }}
					onRemove={() => { setDraft(p => ({ ...p, extras: p.extras.filter((_, i) => i !== picker.extra) })); setPicker(null) }} onClose={() => setPicker(null)} />
			)}
		</div>
	)
}

function Text({ label, value, onChange, upper }: { label: string; value: string; onChange: (v: string) => void; upper?: boolean }) {
	return (
		<label className="block text-sm font-semibold text-slate-900 dark:text-white">{label}
			<input value={value} onChange={e => onChange(upper ? e.target.value.toUpperCase() : e.target.value)} autoComplete="off" autoCapitalize={upper ? 'characters' : 'words'} className="mt-1 w-full h-12 px-3 rounded-lg border border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-800 text-base font-medium text-slate-900 dark:text-white" />
		</label>
	)
}

function Done({ note, customer, onNext, onClose }: { note: string; customer: string; onNext: () => void; onClose: () => void }) {
	return (
		<div className={`${SCREEN} items-center justify-center p-6 text-center`}>
			<div className="w-16 h-16 rounded-full bg-emerald-700 text-white flex items-center justify-center"><Check className="w-8 h-8" /></div>
			<h2 className="mt-4 text-lg font-bold text-slate-900 dark:text-white">Saved for accounts</h2>
			<p className="mt-1 text-sm text-slate-700 dark:text-slate-300">{customer} · draft {note}</p>
			<button type="button" onClick={onNext} className="mt-6 h-12 w-full max-w-xs rounded-lg bg-blue-700 text-white font-bold touch-manipulation">Load the next party</button>
			<button type="button" onClick={onClose} className="mt-2 h-12 w-full max-w-xs rounded-lg font-semibold text-slate-700 dark:text-slate-200 touch-manipulation">Back to the dashboard</button>
		</div>
	)
}
