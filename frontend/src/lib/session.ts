/**
 * Whose page this is, and what happens when somebody else uses the tablet.
 *
 * Every call to the server names the user this page was opened for (the server refuses it when
 * another one has logged in since), and saves on their way are counted so that a lock can wait.
 * Server side: warehousesuite/services/pow_quick_login.py.
 */

export interface Person { id: string; name: string; ready: boolean }
interface Quick { people: Person[]; name?: string; allowed?: boolean; mine?: boolean; can_set?: boolean; idle_minutes?: number }

const boot = () => (window as any).frappe?.boot
/** null: PIN login is switched off and everything is as it was without it. */
export const quick: Quick | null = boot()?.pow_quick ?? null

const cookieUser = () => decodeURIComponent(document.cookie.split('; ').find(row => row.startsWith('user_id='))?.split('=')[1] ?? '')

/** The user this page was opened for. Drafts belong to that user only. */
export function pageUser(): string {
	const name = boot()?.user?.name
	return typeof name === 'string' && name ? name : openedFor
}
const openedFor = cookieUser()
export const isGuest = !pageUser() || pageUser() === 'Guest' || (!!quick && quick.name === undefined)

// ── every request ───────────────────────────────────────────────────────

let saving = 0
const ours = (url: string) => new URL(url, location.href).origin === location.origin
const writes = (method: string) => !['GET', 'HEAD', 'OPTIONS'].includes(method.toUpperCase())

function watchRequests() {
	const open = XMLHttpRequest.prototype.open
	XMLHttpRequest.prototype.open = function (this: XMLHttpRequest, method: string, url: string | URL, ...rest: any[]) {
		(open as any).call(this, method, url, ...(rest.length ? rest : [true]))
		if (!ours(String(url))) return
		if (!isGuest) this.setRequestHeader('X-POW-User', encodeURIComponent(pageUser()))
		if (writes(method)) {
			this.addEventListener('loadstart', () => { saving++ }, { once: true })
			this.addEventListener('loadend', () => { saving-- }, { once: true })
		}
		this.addEventListener('loadend', () => { if (this.status === 401 || this.status === 403) leaveIfOther() }, { once: true })
	} as typeof open

	const fetch_ = window.fetch.bind(window)
	window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
		const request = input instanceof Request ? input : null
		if (!ours(request?.url ?? String(input))) return fetch_(input, init)
		const headers = new Headers(init?.headers ?? request?.headers)
		if (!isGuest) headers.set('X-POW-User', encodeURIComponent(pageUser()))
		const counted = writes(init?.method ?? request?.method ?? 'GET')
		if (counted) saving++
		try {
			const res = await fetch_(input, { ...init, headers })
			if (res.status === 401 || res.status === 403) leaveIfOther()
			return res
		} finally {
			if (counted) saving--
		}
	}
}

async function savesDone(): Promise<boolean> {
	for (let i = 0; i < 300; i++) {
		if (!saving) return true
		await new Promise(done => setTimeout(done, 200))
	}
	return false
}

// ── someone else, or nobody, is logged in now ───────────────────────────

/** Another tab locked the tablet or logged somebody else in: this page is no longer anyone's. */
function leaveIfOther() {
	if (!quick || isGuest || saving || cookieUser() === pageUser()) return
	location.reload()
}

// ── lock ────────────────────────────────────────────────────────────────

const SEEN = 'pow-seen'
let written = 0
const read = () => { try { return Number(localStorage.getItem(SEEN)) || 0 } catch { return 0 } }
/** Shared by all tabs, and still there when the tablet is opened after a break. */
export function touched(always = false) {
	const now = Date.now()
	if (!always && now - written < 3000) return
	written = now
	try { localStorage.setItem(SEEN, String(now)) } catch { /* then this page simply does not lock */ }
}

/**
 * End the ERP session and show the names. Waits for a save that is on its way.
 * Returns why it did not work; on success the page is replaced.
 */
export async function lock(): Promise<string> {
	if (!(await savesDone())) return 'A save is still on its way. Please wait and try again.'
	try {
		const res = await fetch('/api/method/logout', { method: 'POST', headers: { 'X-Frappe-CSRF-Token': (window as any).csrf_token ?? '' } })
		// 401 and 403: this user is logged out already, or somebody else is in. The new page shows which.
		if (!res.ok && res.status !== 401 && res.status !== 403) return 'Changing the user did not work. Please try again.'
	} catch {
		return 'No connection. Changing the user needs one. You can go on working.'
	}
	try { localStorage.removeItem('pow_new_po_data') } catch { /* nothing kept */ }
	location.replace('/pow')
	return ''
}

let watching = false
/** Lock after the idle minutes, if this user has a PIN to come back with. */
export function watchIdle(onLocking: (on: boolean) => void) {
	if (!quick?.mine || isGuest || watching) return
	watching = true
	const minutes = quick.idle_minutes ?? 0
	if (quick.can_set || !read()) touched(true)
	let busy = false
	let retry = 0
	const check = async () => {
		leaveIfOther()
		if (!minutes || busy || saving || Date.now() < retry || Date.now() - read() < minutes * 60_000 || !navigator.onLine) return
		busy = true
		onLocking(true)
		if (await lock()) {
			onLocking(false)
			retry = Date.now() + 20_000
		}
		busy = false
	}
	for (const event of ['pointerdown', 'keydown']) window.addEventListener(event, () => { if (!busy) touched() }, true)
	document.addEventListener('visibilitychange', () => { if (!document.hidden) check() })
	setInterval(check, 5000)
	check()
}

export function startSession() {
	watchRequests()
	// The back button may bring a page of the last user back from memory.
	window.addEventListener('pageshow', e => { if (e.persisted && quick) location.reload() })
}
