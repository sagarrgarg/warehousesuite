import { useCallback, useRef } from 'react'
import { useFrappePostCall } from 'frappe-react-sdk'
import { isError, unwrap } from '@/lib/api'
import { safeUuid } from '@/lib/utils'

/**
 * Like useFrappePostCall, for calls that create stock documents.
 *
 * Sends a request_id that stays the same while the same content is sent again, so a
 * double tap or a retry after a lost reply gets the first document back instead of
 * creating a second one. Other content, or a successful save, starts a new id.
 */
export function useSaveOnce<T = any>(method: string) {
	const { call: post } = useFrappePostCall<T>(method)
	const last = useRef<{ body: string; id: string } | null>(null)

	const call = useCallback(async (args: Record<string, unknown>) => {
		const body = JSON.stringify(args)
		if (last.current?.body !== body) last.current = { body, id: safeUuid() }
		const res = await post({ ...args, request_id: last.current.id })
		if (!isError(unwrap(res))) last.current = null
		return res
	}, [post])

	return { call }
}
