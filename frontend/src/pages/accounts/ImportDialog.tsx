import { CheckCircle2, FileUp, Loader2, XCircle } from 'lucide-react'
import { useMemo, useRef, useState, type DragEvent } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'

import { apiFrom, ConnectionFields, emptyConnection, proxyFrom, type ConnectionValue } from './ConnectionFields'
import { useImportBatch, useStartImport } from './queries'

export type Pair = { name: string; hasJson: boolean }

/** Pairs `.session` with `.json` of the same name for the preview; the server repeats this (and also unpacks `.zip`). */
export function pairFiles(files: { name: string }[]): { pairs: Pair[]; archives: number; ignored: number } {
  const lower = (n: string) => n.toLowerCase()
  const jsons = new Set(files.filter((f) => lower(f.name).endsWith('.json')).map((f) => lower(f.name).slice(0, -5)))
  const pairs = files
    .filter((f) => lower(f.name).endsWith('.session'))
    .map((f) => ({ name: f.name, hasJson: jsons.has(lower(f.name).slice(0, -8)) }))
  const archives = files.filter((f) => lower(f.name).endsWith('.zip')).length
  const ignored = files.filter((f) => !/\.(session|json|zip)$/i.test(f.name)).length
  return { pairs, archives, ignored }
}

type Props = { open: boolean; onOpenChange: (open: boolean) => void }

export function ImportDialog({ open, onOpenChange }: Props) {
  const { t } = useTranslation()
  const [files, setFiles] = useState<File[]>([])
  const [conn, setConn] = useState<ConnectionValue>(emptyConnection)
  const [batchId, setBatchId] = useState<number | null>(null)
  const [dragging, setDragging] = useState(false)
  const input = useRef<HTMLInputElement>(null)
  const start = useStartImport()
  const batch = useImportBatch(batchId)
  const preview = useMemo(() => pairFiles(files), [files])

  function reset(next: boolean) {
    if (!next) {
      setFiles([])
      setBatchId(null)
      start.reset()
    }
    onOpenChange(next)
  }

  function add(list: FileList | File[]) {
    const incoming = Array.from(list)
    setFiles((current) => [...current, ...incoming.filter((f) => !current.some((c) => c.name === f.name && c.size === f.size))])
  }

  function onDrop(e: DragEvent) {
    e.preventDefault()
    setDragging(false)
    add(e.dataTransfer.files)
  }

  function submit() {
    const api = apiFrom(conn)
    const proxy = proxyFrom(conn)
    const options = Object.keys(api).length || proxy ? { ...api, proxy } : null
    start.mutate({ files, options }, { onSuccess: (created) => setBatchId(created.id) })
  }

  const data = batch.data
  return (
    <Dialog open={open} onOpenChange={reset}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle>{t('import.title')}</DialogTitle>
          <DialogDescription>{t('import.description')}</DialogDescription>
        </DialogHeader>

        {batchId === null ? (
          <>
            <div
              onDragOver={(e) => {
                e.preventDefault()
                setDragging(true)
              }}
              onDragLeave={() => setDragging(false)}
              onDrop={onDrop}
              className={`flex flex-col items-center gap-2 rounded-lg border-2 border-dashed p-6 text-center text-sm ${dragging ? 'border-primary bg-accent' : 'border-input'}`}
            >
              <FileUp className="size-6 text-muted-foreground" aria-hidden />
              <p>{t('import.drop')}</p>
              <Button type="button" variant="outline" size="sm" onClick={() => input.current?.click()}>
                {t('import.choose')}
              </Button>
              <input
                ref={input}
                type="file"
                multiple
                accept=".session,.json,.zip"
                className="sr-only"
                data-testid="import-input"
                onChange={(e) => {
                  if (e.target.files) add(e.target.files)
                  e.target.value = ''
                }}
              />
            </div>

            {files.length > 0 && (
              <div className="flex flex-col gap-2">
                <p className="text-sm font-medium">
                  {t('import.found', { count: preview.pairs.length })}
                  {preview.archives > 0 && ` · ${t('import.archives', { count: preview.archives })}`}
                </p>
                {preview.ignored > 0 && (
                  <p className="text-xs text-muted-foreground">{t('import.ignored', { count: preview.ignored })}</p>
                )}
                <ul className="max-h-48 divide-y overflow-y-auto rounded-md border text-sm">
                  {preview.pairs.map((p) => (
                    <li key={p.name} className="flex items-center justify-between gap-3 px-3 py-1.5">
                      <span className="truncate">{p.name}</span>
                      <span className={p.hasJson ? 'text-emerald-600 dark:text-emerald-400' : 'text-muted-foreground'}>
                        {p.hasJson ? t('import.withJson') : t('import.noJson')}
                      </span>
                    </li>
                  ))}
                </ul>
                <button
                  type="button"
                  className="self-start text-xs text-muted-foreground underline"
                  onClick={() => setFiles([])}
                >
                  {t('import.clear')}
                </button>
              </div>
            )}

            <details className="rounded-md border p-3">
              <summary className="cursor-pointer text-sm font-medium">{t('import.options')}</summary>
              <div className="mt-3">
                <p className="mb-3 text-xs text-muted-foreground">{t('import.optionsHint')}</p>
                <ConnectionFields value={conn} onChange={setConn} />
              </div>
            </details>

            {start.error && <Alert>{errorMessage(t, start.error)}</Alert>}
            <DialogFooter>
              <Button variant="outline" onClick={() => reset(false)}>
                {t('common.cancel')}
              </Button>
              <Button disabled={files.length === 0 || start.isPending} onClick={submit}>
                {start.isPending && <Loader2 className="animate-spin" />}
                {t('import.start')}
              </Button>
            </DialogFooter>
          </>
        ) : (
          <>
            {data && (
              <>
                <div className="flex flex-col gap-1.5">
                  <div className="h-2 overflow-hidden rounded-full bg-muted" role="progressbar" aria-valuenow={data.done + data.failed} aria-valuemax={data.total}>
                    <div
                      className="h-full bg-primary transition-all"
                      style={{ width: `${data.total ? ((data.done + data.failed) / data.total) * 100 : 100}%` }}
                    />
                  </div>
                  <p className="text-sm text-muted-foreground">
                    {t('import.progress', { done: data.done, failed: data.failed, pending: data.pending })}
                  </p>
                </div>
                <ul className="max-h-72 divide-y overflow-y-auto rounded-md border text-sm">
                  {data.items.map((item) => (
                    <li key={item.id} className="flex items-start gap-2 px-3 py-2">
                      {item.status === 'pending' && <Loader2 className="mt-0.5 size-4 shrink-0 animate-spin text-muted-foreground" />}
                      {item.status === 'done' && <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-emerald-600" />}
                      {item.status === 'failed' && <XCircle className="mt-0.5 size-4 shrink-0 text-destructive" />}
                      <div className="min-w-0 flex-1">
                        <p className="truncate">{item.filename}</p>
                        {item.status === 'failed' && (
                          <p className="text-xs text-destructive">
                            {t(`errors.${item.error_code}`, { defaultValue: item.error_text ?? t('errors.UNKNOWN') })}
                          </p>
                        )}
                      </div>
                    </li>
                  ))}
                </ul>
                {data.finished && (
                  <p className="text-sm font-medium" role="status">
                    {t('import.finished')}
                  </p>
                )}
              </>
            )}
            {batch.error && <Alert>{errorMessage(t, batch.error)}</Alert>}
            <DialogFooter>
              <Button onClick={() => reset(false)}>{data?.finished ? t('common.close') : t('import.background')}</Button>
            </DialogFooter>
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}
