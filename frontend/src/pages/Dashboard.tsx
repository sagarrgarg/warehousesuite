import { useState, useCallback, useEffect, useMemo, useRef, type CSSProperties } from 'react'
import { useFrappeGetCall } from 'frappe-react-sdk'
import { useSelectedProfile, useProfileOperations, useProfileWarehouses } from '@/hooks/useProfile'
import { useSentBadge } from '@/hooks/useBadges'
import { usePendingMaterialRequests } from '@/hooks/usePendingMaterialRequests'
import { usePendingPowReceives } from '@/hooks/usePendingPowReceives'
import { usePendingWorkOrders } from '@/hooks/usePendingWorkOrders'
import { useCompany } from '@/hooks/useBoot'
import ProfileSwitcher from '@/components/layout/ProfileSwitcher'
import UserMenu from '@/components/session/UserMenu'
import { useOpenScreen } from '@/hooks/useOpenScreen'
import QzStatusDot from '@/components/layout/QzStatusDot'
import ActionGrid from '@/components/layout/ActionGrid'
import PendingMaterialRequestsPanel from '@/components/dashboard/PendingMaterialRequestsPanel'
import PendingReceivesPanel from '@/components/dashboard/PendingReceivesPanel'
import PendingWorkOrdersPanel from '@/components/dashboard/PendingWorkOrdersPanel'
import MRFulfillmentModal from '@/components/dashboard/MRFulfillmentModal'
import RaiseMaterialRequestModal from '@/components/dashboard/RaiseMaterialRequestModal'
import TransferSendModal from '@/components/transfer/TransferSendModal'
import StockCountModal from '@/components/stock-count/StockCountModal'
import ItemInquiryModal from '@/components/item-inquiry/ItemInquiryModal'
import StockConcernsModal from '@/components/concerns/StockConcernsModal'
import NotificationBanner from '@/components/layout/NotificationBanner'
import CreateWorkOrderModal from '@/components/manufacturing/CreateWorkOrderModal'
import DirectManufactureModal from '@/components/manufacturing/DirectManufactureModal'
import WorkOrderDetailModal from '@/components/manufacturing/WorkOrderDetailModal'
import WOManufactureModal from '@/components/manufacturing/WOManufactureModal'
import WORequestMaterialsModal from '@/components/manufacturing/WORequestMaterialsModal'
import ConsumeMaterialDialog from '@/components/manufacturing/ConsumeMaterialDialog'
import FinishManufactureDialog from '@/components/manufacturing/FinishManufactureDialog'
import PurchaseRequestsModal from '@/components/purchase-request/PurchaseRequestsModal'
import SalesOrderPendingReportModal from '@/components/reports/SalesOrderPendingReportModal'
import GrnModal from '@/components/grn/GrnModal'
import DispatchModal from '@/components/dispatch/DispatchModal'
import BarcodeGenModal from '@/components/barcode-generation/BarcodeGenModal'
import { Warehouse, ArrowLeftRight, Hammer, ArrowDownToLine, Sun, Moon, Filter, X, BarChart3, Truck } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { API, formatPowFetchError } from '@/lib/api'
import ItemSearchInput, { type ItemSearchInputHandle } from '@/components/shared/ItemSearchInput'
import { useTheme } from '@/hooks/useTheme'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { usePowColumnLayout, POW_COLUMN_GUTTER_TOTAL_PX } from '@/hooks/usePowColumnLayout'
import type { WODetail, DropdownItem } from '@/types'

function useLiveClock() {
  const [now, setNow] = useState(new Date())
  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), 1000)
    return () => clearInterval(id)
  }, [])
  return now
}

type ModalType = 'transfer-send' | 'stock-count' | 'item-inquiry' | 'purchase-requests' | 'so-pending-report' | 'stock-concerns' | 'barcode-gen' | 'dispatch' | 'grn' | null
type MobileTab = 'work-orders' | 'requests' | 'incoming'

export default function Dashboard() {
  const navigate = useNavigate()
  const {
    selectedProfile, selectedProfileName, setSelectedProfileName,
    profiles, isLoading, profilesError,
  } = useSelectedProfile()

  const company = useCompany()
  const operations = useProfileOperations(selectedProfileName)
  const warehouses = useProfileWarehouses(selectedProfileName)

  const allWarehouseNames = useMemo(() => {
    if (!warehouses) return []
    const seen = new Set<string>()
    return [...warehouses.source_warehouses, ...(warehouses.target_warehouses ?? [])]
      .filter(wh => { if (seen.has(wh.warehouse)) return false; seen.add(wh.warehouse); return true })
      .map(wh => wh.warehouse)
  }, [warehouses])

  const sourceWarehouseNames = useMemo(
    () => warehouses?.source_warehouses.map(w => w.warehouse) ?? [],
    [warehouses],
  )

  const { count: sentBadge, refresh: refreshSent } = useSentBadge(selectedProfileName)

  const {
    requests: pendingMRs,
    isLoading: mrsLoading,
    refresh: refreshMRs,
    error: mrFetchError,
  } = usePendingMaterialRequests(selectedProfileName)

  const {
    receives: pendingReceives,
    isLoading: receivesLoading,
    refresh: refreshReceives,
    error: receivesFetchError,
  } = usePendingPowReceives(selectedProfileName)

  const {
    workOrders,
    isLoading: woLoading,
    refresh: refreshWOs,
    error: woFetchError,
  } = usePendingWorkOrders(selectedProfileName)

  const {
    data: filterItemsData,
    error: filterItemsError,
  } = useFrappeGetCall<{ message: DropdownItem[] }>(API.getItemsForDropdown, {})
  const filterItems = filterItemsData?.message ?? []
  const filterItemsErrorText = filterItemsError
    ? formatPowFetchError(filterItemsError, 'Could not load item list for filter')
    : null

  const profilesErrorText = profilesError
    ? formatPowFetchError(profilesError, 'Could not load POW profiles')
    : null
  const woErrorText = woFetchError
    ? formatPowFetchError(woFetchError, 'Could not load work orders')
    : null
  const mrErrorText = mrFetchError
    ? formatPowFetchError(mrFetchError, 'Could not load transfer requests')
    : null
  const receivesErrorText = receivesFetchError
    ? formatPowFetchError(receivesFetchError, 'Could not load incoming transfers')
    : null
  const [itemFilterCode, setItemFilterCode] = useState<string | null>(null)
  const [warehouseFilter, setWarehouseFilter] = useState<string | null>(null)
  const itemFilterInputRef = useRef<ItemSearchInputHandle>(null)

  const filteredMRs = useMemo(() => {
    let result = pendingMRs
    if (warehouseFilter) {
      result = result.filter(mr =>
        mr.set_warehouse === warehouseFilter || mr.set_from_warehouse === warehouseFilter
      )
    }
    if (itemFilterCode) {
      result = result.filter(mr => mr.lines.some(l => l.item_code === itemFilterCode))
    }
    return result
  }, [pendingMRs, itemFilterCode, warehouseFilter])

  const filteredReceives = useMemo(() => {
    let result = pendingReceives
    if (warehouseFilter) {
      result = result.filter(g =>
        g.dest_warehouse === warehouseFilter || g.source_warehouse === warehouseFilter
      )
    }
    if (itemFilterCode) {
      result = result.filter(g =>
        (g.items || []).some(it => it.item_code === itemFilterCode),
      )
    }
    return result
  }, [pendingReceives, itemFilterCode, warehouseFilter])

  const filteredWorkOrders = useMemo(() => {
    if (!warehouseFilter) return workOrders
    return workOrders.filter(wo =>
      wo.source_warehouse === warehouseFilter || wo.fg_warehouse === warehouseFilter || wo.wip_warehouse === warehouseFilter
    )
  }, [workOrders, warehouseFilter])

  useEffect(() => {
    setItemFilterCode(null)
    setWarehouseFilter(null)
  }, [selectedProfileName])

  // Modal state
  const [activeModal, setActiveModal] = useOpenScreen<NonNullable<ModalType>>('modal', m => ['dispatch', 'grn', 'stock-count'].includes(m))
  const [fulfillMR, setFulfillMR] = useState<string | null>(null)
  const [showRaiseMR, setShowRaiseMR] = useState(false)

  // WO modal state
  const [showCreateWO, setShowCreateWO] = useState(false)
  const [showDirectMfg, setShowDirectMfg] = useState(false)
  const [activeWOName, setActiveWOName] = useState<string | null>(null)
  const [woDetailAction, setWoDetailAction] = useState<'manufacture' | 'request' | 'consume' | 'finish' | null>(null)
  const [woForAction, setWoForAction] = useState<WODetail | null>(null)

  // Mobile tab (work orders first; manufacturing-only tab removed — use WO panel + action bar)
  const [mobileTab, setMobileTab] = useState<MobileTab>('work-orders')

  // Direct-mode toggle: when WMSuite Settings.auto_set_transit = 0, transfers
  // go A → B in one shot. The Incoming tab, header chip and desktop column are
  // hidden then, unless something is still in transit.
  const { data: wmSettingsData } = useFrappeGetCall<{ message: { auto_set_transit?: 0 | 1 } }>(
    API.getWmsuiteSettings,
    undefined,
  )
  // With the switch off, stock that is already on the way must still be receivable.
  const useTransit = (wmSettingsData?.message?.auto_set_transit ?? 1) === 1 || pendingReceives.length > 0

  // Material Request panel visibility (cascade resolved server-side in
  // get_pow_profile_operations: global WMSuite kill switch AND per-profile
  // flag). Default true when older API omits the field.
  const showMRPanel = operations?.show_material_request_panel ?? true

  // Auto-fallback mobile tab if user was on a tab that just got hidden.
  useEffect(() => {
    if (!useTransit && mobileTab === 'incoming') setMobileTab('work-orders')
    if (!showMRPanel && mobileTab === 'requests') setMobileTab('work-orders')
  }, [useTransit, showMRPanel, mobileTab])

  const blockGlobalItemTypeahead =
    Boolean(activeModal) ||
    Boolean(fulfillMR) ||
    showRaiseMR ||
    showCreateWO ||
    showDirectMfg ||
    Boolean(activeWOName) ||
    Boolean(woDetailAction)

  useEffect(() => {
    if (blockGlobalItemTypeahead) return
    const onKeyDown = (e: KeyboardEvent) => {
      const t = e.target
      if (t instanceof HTMLElement) {
        const tag = t.tagName
        if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return
        if (t.isContentEditable) return
      }
      if (e.ctrlKey || e.metaKey || e.altKey) return
      if (e.key.length !== 1) return
      const handle = itemFilterInputRef.current
      if (!handle) return
      handle.ingestPrintableKey(e.key)
      e.preventDefault()
    }
    window.addEventListener('keydown', onKeyDown, true)
    return () => window.removeEventListener('keydown', onKeyDown, true)
  }, [blockGlobalItemTypeahead])

  const { theme, toggle: toggleTheme } = useTheme()
  const smUp = useMediaQuery('(min-width: 640px)')
  const reduceMotion = useMediaQuery('(prefers-reduced-motion: reduce)')
  const desktopColumnsRef = useRef<HTMLElement | null>(null)
  const { dragging, startDrag, setPreset, columnWidths } = usePowColumnLayout(desktopColumnsRef)

  // Renormalize column widths when any of the three columns is hidden, so
  // the remaining ones expand to fill the freed space instead of leaving a
  // gap. The gutter count = (visible columns - 1) × per-gutter px.
  const visibleColumnSum =
    columnWidths.w0 +
    (showMRPanel ? columnWidths.w1 : 0) +
    (useTransit ? columnWidths.w2 : 0)
  const visibleColumnCount = 1 + (showMRPanel ? 1 : 0) + (useTransit ? 1 : 0)
  const visibleGutterPx = (POW_COLUMN_GUTTER_TOTAL_PX / 2) * Math.max(0, visibleColumnCount - 1)
  const desktopColStyle = (fraction: number): CSSProperties => ({
    width: `calc((100% - ${visibleGutterPx}px) * ${visibleColumnSum > 0 ? fraction / visibleColumnSum : 1})`,
    flex: 'none',
    transition:
      dragging || reduceMotion ? undefined : 'width 320ms cubic-bezier(0.33, 1, 0.68, 1)',
  })

  const now = useLiveClock()

  const dateLabel = smUp
    ? now.toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' })
    : now.toLocaleDateString(undefined, { day: 'numeric', month: 'short' })
  const timeLabel = smUp
    ? now.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', second: '2-digit' })
    : now.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })

  const refreshAll = useCallback(() => {
    refreshSent(); refreshMRs(); refreshReceives(); refreshWOs()
  }, [refreshSent, refreshMRs, refreshReceives, refreshWOs])

  const closeModal = useCallback(() => { setActiveModal(null); refreshAll() }, [refreshAll])
  const closeFulfillment = useCallback(() => { setFulfillMR(null); refreshAll() }, [refreshAll])
  const closeRaiseMR = useCallback(() => { setShowRaiseMR(false); refreshAll() }, [refreshAll])

  const closeWODetail = useCallback(() => {
    setActiveWOName(null)
    setWoDetailAction(null)
    setWoForAction(null)
    refreshAll()
  }, [refreshAll])

  const closeWOAction = useCallback(() => {
    setWoDetailAction(null)
    setWoForAction(null)
    refreshAll()
  }, [refreshAll])

  const handleWODone = useCallback(() => {
    setWoDetailAction(null)
    setWoForAction(null)
    setActiveWOName(null)
    refreshAll()
  }, [refreshAll])

  if (isLoading) {
    return (
      <div className="flex items-center justify-center min-h-dvh bg-slate-50 dark:bg-slate-900">
        <div className="flex flex-col items-center gap-3">
          <div className="animate-spin rounded-full h-8 w-8 border-2 border-slate-300 dark:border-slate-600 border-t-slate-300" />
          <p className="text-sm text-slate-500 dark:text-slate-400">Loading...</p>
        </div>
      </div>
    )
  }

  if (profilesErrorText) {
    return (
      <div className="flex items-center justify-center min-h-dvh bg-slate-50 dark:bg-slate-900 p-4">
        <div className="text-center bg-white dark:bg-slate-800 border border-red-200 dark:border-red-900/50 rounded-lg p-8 max-w-md w-full">
          <h2 className="text-sm font-bold text-red-700 dark:text-red-400 mb-2">Could not load POW profiles</h2>
          <p className="text-xs text-slate-700 dark:text-slate-300 whitespace-pre-wrap break-words">{profilesErrorText}</p>
        </div>
      </div>
    )
  }

  if (profiles.length === 0) {
    return (
      <div className="flex items-center justify-center min-h-dvh bg-slate-50 dark:bg-slate-900">
        <div className="text-center bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded p-8 max-w-sm w-full">
          <Warehouse className="w-10 h-10 text-slate-500 mx-auto mb-3" />
          <h2 className="text-sm font-bold text-slate-700 dark:text-slate-200 mb-1">No profiles assigned</h2>
          <p className="text-xs text-slate-500 dark:text-slate-400">Ask your administrator to assign a POW Profile to your account.</p>
          <div className="mt-4 flex justify-center"><UserMenu /></div>
        </div>
      </div>
    )
  }

  const handleAction = (action: string) => {
    switch (action) {
      case 'transfer-send': case 'stock-count': case 'item-inquiry': case 'purchase-requests': case 'so-pending-report': case 'stock-concerns': case 'barcode-gen': case 'dispatch': case 'grn':
        setActiveModal(action as ModalType)
        break
      case 'direct-manufacture':
        setShowDirectMfg(true)
        break
    }
  }

  const pendingReceiveCount = filteredReceives.filter(r => r.status !== 'Complete').length
  const pendingReceiveTotal = pendingReceives.filter(r => r.status !== 'Complete').length
  const shortfallWOCount = filteredWorkOrders.filter(wo => wo.shortfall_count > 0).length

  const TABS: { id: MobileTab; label: string; count?: number; icon: React.ReactNode; accent: string; activeBg: string; activeDot: string }[] = [
    {
      id: 'work-orders',
      label: 'WO',
      count: filteredWorkOrders.length,
      icon: <Hammer className="w-4 h-4" />,
      accent: 'text-purple-700 dark:text-purple-400',
      activeBg: 'bg-purple-500/15',
      activeDot: 'bg-purple-400',
    },
    ...(showMRPanel
      ? [{
          id: 'requests' as MobileTab,
          label: 'Requests',
          count: filteredMRs.length,
          icon: <ArrowLeftRight className="w-4 h-4" />,
          accent: 'text-blue-600 dark:text-blue-400',
          activeBg: 'bg-blue-500/15',
          activeDot: 'bg-blue-400',
        }]
      : []),
    ...(useTransit
      ? [{
          id: 'incoming' as MobileTab,
          label: 'Incoming',
          count: pendingReceiveCount,
          icon: <ArrowDownToLine className="w-4 h-4" />,
          accent: 'text-violet-600 dark:text-violet-400',
          activeBg: 'bg-violet-500/15',
          activeDot: 'bg-violet-400',
        }]
      : []),
  ]

  return (
    <div className="h-dvh bg-slate-100 dark:bg-slate-900 flex flex-col overflow-hidden">
      {/* ── Header: brand + counts + controls ─────────────── */}
      <header className="bg-slate-50 dark:bg-slate-900 text-slate-600 dark:text-slate-300 shrink-0 border-b border-slate-200/80 dark:border-slate-800">
        <div className="flex items-center gap-1.5 sm:gap-2 px-2.5 sm:px-3 py-1 pt-[max(0.25rem,env(safe-area-inset-top))]">
          <span className="text-sm font-black text-slate-900 dark:text-white tracking-tight shrink-0">POW</span>
          {selectedProfile && (
            <span
              className={`text-[10px] sm:text-xs text-slate-500 dark:text-slate-400 truncate min-w-0 ${
                profiles.length > 1 ? 'hidden sm:inline' : ''
              } max-w-[8rem]`}
              title={selectedProfile.name1 ?? selectedProfile.name}
            >
              {selectedProfile.name1 ?? selectedProfile.name}
            </span>
          )}

          {/* Inline counts */}
          <div className="flex items-center gap-2 sm:gap-3 ml-1 text-[10px] tabular-nums overflow-x-auto no-scrollbar">
            <span className="flex items-center gap-0.5 shrink-0" title={`${filteredWorkOrders.length} work orders${shortfallWOCount ? ` (${shortfallWOCount} short)` : ''}`}>
              <span className="w-1.5 h-1.5 rounded-full bg-purple-400" />
              <span className="font-bold text-slate-900 dark:text-white">{filteredWorkOrders.length}</span>
              {shortfallWOCount > 0 && <span className="text-red-500 font-bold hidden sm:inline">!</span>}
            </span>
            {showMRPanel && (
              <span className="flex items-center gap-0.5 shrink-0" title={`${filteredMRs.length} transfer requests`}>
                <span className="w-1.5 h-1.5 rounded-full bg-blue-400" />
                <span className="font-bold text-slate-900 dark:text-white">{filteredMRs.length}</span>
              </span>
            )}
            {useTransit && (
              <span className="flex items-center gap-0.5 shrink-0" title={`${pendingReceiveCount} incoming`}>
                <span className="w-1.5 h-1.5 rounded-full bg-violet-400" />
                <span className="font-bold text-slate-900 dark:text-white">{pendingReceiveCount}</span>
              </span>
            )}
            <span className="flex items-center gap-0.5 shrink-0" title={`${sentBadge} sent`}>
              <span className="w-1.5 h-1.5 rounded-full bg-orange-400" />
              <span className="font-bold text-slate-900 dark:text-white">{sentBadge}</span>
            </span>
          </div>

          <div className="flex items-center gap-1 sm:gap-1.5 ml-auto shrink-0">
            <span className="text-[10px] sm:text-xs font-mono text-slate-600 dark:text-slate-300 tabular-nums hidden sm:inline">
              {timeLabel}
            </span>
            <QzStatusDot />
            <button type="button" onClick={() => navigate('/so-tracker')} title="SO Dispatch & Delivery Tracker"
              className="w-7 h-7 flex items-center justify-center rounded text-slate-500 hover:text-blue-600 hover:bg-blue-100/80 dark:text-slate-400 dark:hover:text-blue-300 dark:hover:bg-blue-950/50 cursor-pointer">
              <Truck className="w-3.5 h-3.5" />
            </button>
            <button type="button" onClick={() => navigate('/analytics')} title="Analytics"
              className="w-7 h-7 flex items-center justify-center rounded text-slate-500 hover:text-violet-600 hover:bg-violet-100/80 dark:text-slate-400 dark:hover:text-violet-300 dark:hover:bg-violet-950/50 cursor-pointer">
              <BarChart3 className="w-3.5 h-3.5" />
            </button>
            <button type="button" onClick={toggleTheme} title={theme === 'dark' ? 'Light mode' : 'Dark mode'}
              className="w-7 h-7 flex items-center justify-center rounded text-slate-500 hover:text-slate-800 hover:bg-slate-200/80 dark:text-slate-400 dark:hover:text-white dark:hover:bg-slate-800 cursor-pointer">
              {theme === 'dark' ? <Sun className="w-3.5 h-3.5" /> : <Moon className="w-3.5 h-3.5" />}
            </button>
            <ProfileSwitcher profiles={profiles} selectedProfileName={selectedProfileName} onSelect={setSelectedProfileName} />
            <UserMenu />
          </div>
        </div>
      </header>

      {/* ── Notification banner ─ */}
      <NotificationBanner powProfileName={selectedProfileName} />

      {/* ── Filter bar (item + warehouse + desktop column presets) ─ */}
      <div className="shrink-0 px-2 sm:px-3 py-1 bg-slate-50/90 dark:bg-slate-900/80 border-b border-slate-200 dark:border-slate-700">
        {filterItemsErrorText && (
          <p className="text-[10px] text-red-600 dark:text-red-400 mb-1 font-medium px-0.5 whitespace-pre-wrap break-words" role="alert">
            {filterItemsErrorText}
          </p>
        )}
        <div className="flex items-center gap-1.5 sm:gap-2">
          <Filter className="w-3 h-3 text-slate-400 shrink-0" />
          <div className="flex-1 min-w-0 sm:max-w-sm">
            <ItemSearchInput
              ref={itemFilterInputRef}
              items={filterItems}
              value={itemFilterCode ?? ''}
              onSelect={code => setItemFilterCode(code ? code : null)}
              placeholder="Filter by item…"
            />
          </div>
          {itemFilterCode && (
            <button type="button" onClick={() => setItemFilterCode(null)}
              className="shrink-0 text-[10px] font-semibold text-slate-500 hover:text-slate-900 dark:hover:text-white px-1.5 py-0.5 rounded bg-slate-100 dark:bg-slate-800 cursor-pointer">
              <X className="w-3 h-3" />
            </button>
          )}
          <span className="w-px h-3.5 bg-slate-200 dark:bg-slate-700 shrink-0" />
          <Warehouse className="w-3 h-3 text-slate-400 shrink-0" />
          <select
            className="min-w-0 max-w-[120px] sm:max-w-[180px] appearance-none bg-transparent border-none text-[11px] text-slate-900 dark:text-slate-100 focus:outline-none truncate cursor-pointer"
            value={warehouseFilter ?? ''}
            onChange={e => setWarehouseFilter(e.target.value || null)}
          >
            <option value="">All WH</option>
            {allWarehouseNames.map(wh => (
              <option key={wh} value={wh}>{wh.replace(/ - [A-Z0-9]+$/i, '')}</option>
            ))}
          </select>
          {warehouseFilter && (
            <button type="button" onClick={() => setWarehouseFilter(null)}
              className="shrink-0 text-slate-400 hover:text-slate-900 dark:hover:text-white cursor-pointer">
              <X className="w-3 h-3" />
            </button>
          )}

          {/* Desktop column presets (inline) */}
          <div className="hidden lg:flex items-center gap-1 ml-auto text-[10px]">
            <span className="w-px h-3.5 bg-slate-200 dark:bg-slate-700 shrink-0 mr-0.5" />
            {(['equal', 'wo', 'mr', 'incoming'] as const).map(p => (
              <button key={p} type="button" onClick={() => setPreset(p)}
                className="px-1.5 py-0.5 rounded border border-slate-200 dark:border-slate-600 bg-white dark:bg-slate-800 font-semibold text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-700 cursor-pointer"
                title={`${p} column layout`}
              >
                {p === 'equal' ? '=' : p === 'wo' ? 'WO' : p === 'mr' ? 'Req' : 'In'}
              </button>
            ))}
          </div>
        </div>
      </div>

      {/* Mobile: stacked panels + tab visibility */}
      <section className="flex-1 flex flex-col min-h-0 overflow-hidden lg:hidden">
        <div className={`flex-1 flex-col min-h-0 overflow-hidden border-b border-slate-200 dark:border-slate-700 ${mobileTab === 'work-orders' ? 'flex' : 'hidden'}`}>
          <PendingWorkOrdersPanel
            workOrders={filteredWorkOrders}
            isLoading={woLoading}
            fetchError={woErrorText}
            onOpen={(woName) => setActiveWOName(woName)}
            onCreateNew={() => setShowCreateWO(true)}
            onDirectMake={() => setShowDirectMfg(true)}
          />
        </div>
        <div className={`flex-1 flex-col min-h-0 overflow-hidden border-b border-slate-200 dark:border-slate-700 ${showMRPanel && mobileTab === 'requests' ? 'flex' : 'hidden'}`}>
          <PendingMaterialRequestsPanel
            requests={filteredMRs}
            isLoading={mrsLoading}
            fetchError={mrErrorText}
            onFulfill={(mrName) => setFulfillMR(mrName)}
            onRaise={() => setShowRaiseMR(true)}
            filterEmptyHint={itemFilterCode ? 'No open transfer requests include this item.' : undefined}
          />
        </div>
        <div className={`flex-1 flex-col min-h-0 overflow-hidden ${useTransit && mobileTab === 'incoming' ? 'flex' : 'hidden'}`}>
          <PendingReceivesPanel
            receives={filteredReceives}
            isLoading={receivesLoading}
            fetchError={receivesErrorText}
            company={company}
            onReceived={refreshAll}
            filterEmptyHint={itemFilterCode ? 'No incoming transfers include this item.' : undefined}
            powProfileName={selectedProfileName}
            onSend={() => setActiveModal('transfer-send')}
          />
        </div>
      </section>

      {/* Desktop: WO | MR | Incoming with drag gutters */}
      <section
        ref={desktopColumnsRef}
        className="hidden lg:flex flex-1 flex-row min-h-0 overflow-hidden min-w-0"
      >
        <div
          style={desktopColStyle(columnWidths.w0)}
          className="flex flex-col min-h-0 overflow-hidden min-w-[11rem] border-r border-slate-200 dark:border-slate-700"
        >
          <PendingWorkOrdersPanel
            workOrders={filteredWorkOrders}
            isLoading={woLoading}
            fetchError={woErrorText}
            onOpen={(woName) => setActiveWOName(woName)}
            onCreateNew={() => setShowCreateWO(true)}
            onDirectMake={() => setShowDirectMfg(true)}
          />
        </div>
        {showMRPanel && (
          <>
            <div
              role="separator"
              aria-orientation="vertical"
              aria-label="Resize work orders and transfer requests column widths"
              className={`w-1.5 shrink-0 self-stretch max-h-full cursor-col-resize select-none touch-none flex flex-col items-center justify-center rounded-full my-2 mx-0.5 border-0 p-0 transition-[background-color,transform] duration-200 ${
                dragging
                  ? 'bg-blue-500/50 scale-[1.05]'
                  : 'bg-slate-300/50 dark:bg-slate-600/40 hover:bg-blue-400/40 dark:hover:bg-blue-500/35 active:scale-[0.98]'
              }`}
              onMouseDown={startDrag(0)}
            />
            <div
              style={desktopColStyle(columnWidths.w1)}
              className="flex flex-col min-h-0 overflow-hidden min-w-[11rem] border-r border-slate-200 dark:border-slate-700"
            >
              <PendingMaterialRequestsPanel
                requests={filteredMRs}
                isLoading={mrsLoading}
                fetchError={mrErrorText}
                onFulfill={(mrName) => setFulfillMR(mrName)}
                onRaise={() => setShowRaiseMR(true)}
                filterEmptyHint={itemFilterCode ? 'No open transfer requests include this item.' : undefined}
              />
            </div>
          </>
        )}
        {useTransit && (
          <>
            <div
              role="separator"
              aria-orientation="vertical"
              aria-label="Resize transfer requests and incoming column widths"
              className={`w-1.5 shrink-0 self-stretch max-h-full cursor-col-resize select-none touch-none flex flex-col items-center justify-center rounded-full my-2 mx-0.5 border-0 p-0 transition-[background-color,transform] duration-200 ${
                dragging
                  ? 'bg-blue-500/50 scale-[1.05]'
                  : 'bg-slate-300/50 dark:bg-slate-600/40 hover:bg-blue-400/40 dark:hover:bg-blue-500/35 active:scale-[0.98]'
              }`}
              onMouseDown={startDrag(1)}
            />
            <div
              style={desktopColStyle(columnWidths.w2)}
              className="flex flex-col min-h-0 overflow-hidden min-w-[11rem]"
            >
              <PendingReceivesPanel
                receives={filteredReceives}
                isLoading={receivesLoading}
                fetchError={receivesErrorText}
                company={company}
                onReceived={refreshAll}
                filterEmptyHint={itemFilterCode ? 'No incoming transfers include this item.' : undefined}
                powProfileName={selectedProfileName}
                onSend={() => setActiveModal('transfer-send')}
              />
            </div>
          </>
        )}
      </section>

      {/* ── Bottom Nav Tabs (mobile) ────────────────────────── */}
      <nav
        className="lg:hidden shrink-0 bg-slate-50 dark:bg-slate-900 border-t border-slate-200/60 dark:border-slate-700/60 pb-[max(0.25rem,env(safe-area-inset-bottom))]"
        aria-label="Dashboard sections"
      >
        <div className="flex">
          {TABS.map(tab => {
            const active = mobileTab === tab.id
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => setMobileTab(tab.id)}
                className={`flex-1 flex flex-col items-center justify-center gap-0.5 py-2.5 min-h-[3.25rem] transition-colors cursor-pointer touch-manipulation relative ${
                  active
                    ? tab.activeBg
                    : 'text-slate-500 dark:text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800 active:bg-slate-200/80 dark:active:bg-slate-800/80'
                }`}
              >
                {active && (
                  <span className={`absolute top-0 left-3 right-3 h-0.5 rounded-full ${tab.activeDot}`} aria-hidden />
                )}
                <span className={`transition-colors ${active ? tab.accent : ''}`}>
                  {tab.icon}
                </span>
                <span className={`text-[11px] font-bold tracking-wide transition-colors ${active ? tab.accent : ''}`}>
                  {tab.label}
                </span>
                {tab.count !== undefined && tab.count > 0 && (
                  <span
                    className={`absolute top-1 right-2 min-w-[18px] h-[18px] flex items-center justify-center rounded-full text-[9px] font-black px-1 leading-none shadow-sm ${
                      active
                        ? `${tab.activeDot} text-white`
                        : 'bg-slate-200 dark:bg-slate-700 text-slate-700 dark:text-slate-200 ring-1 ring-slate-300/80 dark:ring-slate-600'
                    }`}
                  >
                    {tab.count > 99 ? '99+' : tab.count}
                  </span>
                )}
              </button>
            )
          })}
        </div>
      </nav>

      {/* ── Action Toolbar ─────────────────────────────────── */}
      <div className="shrink-0 overflow-visible bg-slate-50 dark:bg-slate-900 border-t border-slate-200 dark:border-slate-700 px-3 pt-0.5 pb-[max(0.375rem,env(safe-area-inset-bottom))]">
        <ActionGrid operations={operations} onAction={handleAction} sentBadge={sentBadge} />
      </div>

      {/* ── Standard Modals ────────────────────────────────── */}
      {showRaiseMR && warehouses && selectedProfile && (
        <RaiseMaterialRequestModal open onClose={closeRaiseMR} warehouses={warehouses} defaultWarehouse={null} powProfileName={selectedProfileName} />
      )}
      {fulfillMR && warehouses && selectedProfile && (
        <MRFulfillmentModal open onClose={closeFulfillment} mrName={fulfillMR} company={selectedProfile.company} profileWarehouses={warehouses} sourceWarehouses={sourceWarehouseNames} defaultWarehouse={null} powProfileName={selectedProfileName} />
      )}
      {activeModal === 'transfer-send' && warehouses && selectedProfile && (
        <TransferSendModal open onClose={closeModal} warehouses={warehouses} defaultWarehouse={null} powProfileName={selectedProfileName} />
      )}
      {activeModal === 'dispatch' && selectedProfileName && (
        <DispatchModal onClose={closeModal} powProfileName={selectedProfileName} />
      )}
      {activeModal === 'grn' && warehouses && selectedProfileName && (
        <GrnModal onClose={closeModal} powProfileName={selectedProfileName} warehouses={warehouses} />
      )}
      {activeModal === 'stock-count' && warehouses && selectedProfile && (
        <StockCountModal open onClose={closeModal} warehouses={warehouses} powProfileName={selectedProfileName} />
      )}
      {activeModal === 'item-inquiry' && warehouses && (
        <ItemInquiryModal open onClose={closeModal} allowedWarehouses={warehouses.source_warehouses.map(w => w.warehouse)} powProfileName={selectedProfileName} hasQZBridge={!!operations?.qzbridge} />
      )}
      {activeModal === 'purchase-requests' && selectedProfileName && (
        <PurchaseRequestsModal
          open
          onClose={closeModal}
          powProfileName={selectedProfileName}
        />
      )}
      {activeModal === 'so-pending-report' && selectedProfileName && (
        <SalesOrderPendingReportModal
          open
          onClose={closeModal}
          powProfileName={selectedProfileName}
        />
      )}
      {activeModal === 'stock-concerns' && selectedProfileName && (
        <StockConcernsModal
          open
          onClose={closeModal}
          powProfileName={selectedProfileName}
        />
      )}
      <BarcodeGenModal 
        open={activeModal === 'barcode-gen'} 
        onClose={closeModal} 
      />

      {/* ── Work Order Modals ──────────────────────────────── */}
      {showCreateWO && warehouses && selectedProfileName && (
        <CreateWorkOrderModal
          open
          onClose={() => { setShowCreateWO(false); refreshWOs() }}
          warehouses={warehouses}
          powProfileName={selectedProfileName}
        />
      )}
      {showDirectMfg && warehouses && selectedProfileName && (
        <DirectManufactureModal
          open
          onClose={() => setShowDirectMfg(false)}
          warehouses={warehouses}
          powProfileName={selectedProfileName}
        />
      )}
      {activeWOName && !woDetailAction && (
        <WorkOrderDetailModal
          open
          woName={activeWOName}
          onClose={closeWODetail}
          onManufacture={(wo) => { setWoForAction(wo); setWoDetailAction('manufacture') }}
          onRequestMaterials={(wo) => { setWoForAction(wo); setWoDetailAction('request') }}
          continuousMode={!!operations?.continuous_manufacturing}
          onConsume={(wo) => { setWoForAction(wo); setWoDetailAction('consume') }}
          onFinish={(wo) => { setWoForAction(wo); setWoDetailAction('finish') }}
          powProfileName={selectedProfileName}
        />
      )}
      {woDetailAction === 'manufacture' && woForAction && (
        <WOManufactureModal
          open
          wo={woForAction}
          onClose={closeWOAction}
          onDone={handleWODone}
          powProfileName={selectedProfileName}
        />
      )}
      {woDetailAction === 'consume' && woForAction && (
        <ConsumeMaterialDialog
          open
          wo={woForAction}
          onClose={closeWOAction}
          onDone={handleWODone}
          powProfileName={selectedProfileName}
        />
      )}
      {woDetailAction === 'finish' && woForAction && (
        <FinishManufactureDialog
          open
          wo={woForAction}
          onClose={closeWOAction}
          onDone={handleWODone}
          powProfileName={selectedProfileName}
        />
      )}
      {woDetailAction === 'request' && woForAction && warehouses && (
        <WORequestMaterialsModal
          open
          wo={woForAction}
          warehouses={warehouses}
          onClose={closeWOAction}
          onDone={handleWODone}
          powProfileName={selectedProfileName}
        />
      )}
    </div>
  )
}
