import { Download } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'

import { useAccountActions, type SessionExport } from './queries'

function download(result: SessionExport) {
  const bytes =
    result.format === 'file' ? Uint8Array.from(atob(result.content), (c) => c.charCodeAt(0)) : new TextEncoder().encode(result.content)
  const url = URL.createObjectURL(new Blob([bytes], { type: 'application/octet-stream' }))
  const link = document.createElement('a')
  link.href = url
  link.download = result.filename
  link.click()
  URL.revokeObjectURL(url)
}

/** Owner only (docs/modules/admin.md, section 5): the account's session for a check in the last resort. A reason is
 * required and the export is written to the audit log; the secret is shown once and not kept. */
export function SessionExportCard({ accountId }: { accountId: number }) {
  const { t } = useTranslation()
  const { exportSession } = useAccountActions(accountId)
  const [open, setOpen] = useState(false)
  const [reason, setReason] = useState('')
  const [format, setFormat] = useState<'string' | 'file'>('string')
  const result = exportSession.data

  function close() {
    setOpen(false)
    setReason('')
    exportSession.reset()
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('admin.session.title')}</CardTitle>
        <CardDescription>{t('admin.session.hint')}</CardDescription>
      </CardHeader>
      <CardContent>
        <Button variant="outline" onClick={() => setOpen(true)}>
          {t('admin.session.export')}
        </Button>
      </CardContent>
      <Dialog open={open} onOpenChange={(o) => !o && close()}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t('admin.session.title')}</DialogTitle>
            <DialogDescription>{result ? t('admin.session.once') : t('admin.session.audited')}</DialogDescription>
          </DialogHeader>
          {result ? (
            <div className="flex flex-col gap-3">
              {result.format === 'string' ? (
                <textarea
                  readOnly
                  aria-label={t('admin.session.value')}
                  className="h-32 w-full rounded-md border bg-muted/30 p-2 font-mono text-xs break-all"
                  value={result.content}
                  onFocus={(e) => e.currentTarget.select()}
                />
              ) : (
                <p className="text-sm">{result.filename}</p>
              )}
              {result.api_id != null && (
                <p className="font-mono text-xs break-all">
                  api_id: {result.api_id} · api_hash: {result.api_hash}
                </p>
              )}
              <Button variant="outline" className="w-fit" onClick={() => download(result)}>
                <Download className="size-4" /> {t('admin.session.download')}
              </Button>
              <DialogFooter>
                <Button onClick={close}>{t('admin.session.done')}</Button>
              </DialogFooter>
            </div>
          ) : (
            <div className="flex flex-col gap-3">
              <div className="flex flex-col gap-1">
                <Label htmlFor="export-format">{t('admin.session.format')}</Label>
                <Select id="export-format" value={format} onChange={(e) => setFormat(e.target.value as 'string' | 'file')}>
                  <option value="string">{t('admin.session.asString')}</option>
                  <option value="file">{t('admin.session.asFile')}</option>
                </Select>
              </div>
              <div className="flex flex-col gap-1">
                <Label htmlFor="export-reason">{t('admin.moderation.reason')}</Label>
                <Input id="export-reason" value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} />
                <p className="text-xs text-muted-foreground">{t('admin.session.reasonHint')}</p>
              </div>
              {exportSession.error != null && <Alert>{errorMessage(t, exportSession.error)}</Alert>}
              <DialogFooter>
                <Button variant="outline" onClick={close}>
                  {t('common.cancel')}
                </Button>
                <Button
                  variant="destructive"
                  disabled={exportSession.isPending || reason.trim().length < 10}
                  onClick={() => exportSession.mutate({ reason: reason.trim(), format })}
                >
                  {t('admin.session.export')}
                </Button>
              </DialogFooter>
            </div>
          )}
        </DialogContent>
      </Dialog>
    </Card>
  )
}
