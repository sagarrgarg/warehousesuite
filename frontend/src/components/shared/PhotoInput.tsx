import { useRef, useState } from 'react'
import { useFrappeFileUpload } from 'frappe-react-sdk'
import { Camera, Check, X } from 'lucide-react'
import { formatPowFetchError } from '@/lib/api'

const MAX_SIDE = 2000

/** Phone cameras make files of many MB; a bill stays readable at this size. */
export async function shrink(file: File): Promise<File> {
	if (!file.type.startsWith('image/')) return file
	try {
		const image = await createImageBitmap(file)
		const scale = Math.min(1, MAX_SIDE / Math.max(image.width, image.height))
		if (scale === 1 && file.size < 1_500_000) return file
		const canvas = document.createElement('canvas')
		canvas.width = Math.round(image.width * scale)
		canvas.height = Math.round(image.height * scale)
		canvas.getContext('2d')!.drawImage(image, 0, 0, canvas.width, canvas.height)
		const blob = await new Promise<Blob | null>(done => canvas.toBlob(done, 'image/jpeg', 0.85))
		return blob ? new File([blob], file.name.replace(/\.\w+$/, '') + '.jpg', { type: 'image/jpeg' }) : file
	} catch {
		return file
	}
}

/** Take or choose a photo (or PDF). It is stored as a private file. */
export default function PhotoInput({ label, value, onChange }: { label: string; value: string; onChange: (url: string) => void }) {
	const input = useRef<HTMLInputElement>(null)
	const { upload, loading } = useFrappeFileUpload()
	const [problem, setProblem] = useState('')

	const add = async (file?: File) => {
		if (!file) return
		setProblem('')
		try {
			const saved = await upload(await shrink(file), { isPrivate: true })
			onChange(saved.file_url)
		} catch (err) {
			setProblem(formatPowFetchError(err, 'The photo was not saved. Try again.'))
		}
	}

	return (
		<div>
			<input ref={input} type="file" accept="image/*,application/pdf" hidden aria-label={label} onChange={e => { add(e.target.files?.[0]); e.target.value = '' }} />
			{value ? (
				<div className="h-12 pl-3 rounded-lg border-2 border-emerald-700 flex items-center gap-2 text-sm font-semibold text-slate-900 dark:text-white">
					<Check className="w-5 h-5 text-emerald-700" />
					<a href={value} target="_blank" rel="noreferrer" className="flex-1 underline">{label} added</a>
					<button type="button" aria-label={`Remove ${label}`} onClick={() => onChange('')} className="w-12 h-full flex items-center justify-center text-slate-500 touch-manipulation"><X className="w-5 h-5" /></button>
				</div>
			) : (
				<button type="button" disabled={loading} onClick={() => input.current?.click()} className="w-full h-12 rounded-lg border-2 border-dashed border-slate-400 text-sm font-semibold text-slate-800 dark:text-slate-100 flex items-center justify-center gap-2 touch-manipulation">
					<Camera className="w-5 h-5" /> {loading ? 'Saving the photo…' : label}
				</button>
			)}
			{problem && <p role="alert" className="mt-1 text-sm text-red-700 dark:text-red-400">{problem}</p>}
		</div>
	)
}
