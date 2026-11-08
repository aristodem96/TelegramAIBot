import { Loader2, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select } from '@/components/ui/select'
import { formatDateTime } from '@/lib/format'

import { useAddStopWord, useRemoveStopWord, useStopWords, useTestStopWords, type StopWordKind } from './queries'

function AddForm() {
  const { t } = useTranslation()
  const add = useAddStopWord()
  const [kind, setKind] = useState<StopWordKind>('word')
  const [pattern, setPattern] = useState('')
  const [note, setNote] = useState('')
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('admin.stopWords.addTitle')}</CardTitle>
        <CardDescription>{t('admin.stopWords.hint')}</CardDescription>
      </CardHeader>
      <CardContent>
        <form
          className="flex flex-col gap-3"
          onSubmit={(e) => {
            e.preventDefault()
            add.mutate({ kind, pattern, note: note.trim() || null }, { onSuccess: () => (setPattern(''), setNote('')) })
          }}
        >
          {add.error && <Alert>{errorMessage(t, add.error)}</Alert>}
          <div className="grid gap-3 sm:grid-cols-[10rem_1fr_1fr]">
            <div className="flex flex-col gap-1">
              <Label htmlFor="sw-kind">{t('admin.stopWords.kind')}</Label>
              <Select id="sw-kind" value={kind} onChange={(e) => setKind(e.target.value as StopWordKind)}>
                <option value="word">{t('admin.stopWords.word')}</option>
                <option value="domain">{t('admin.stopWords.domain')}</option>
              </Select>
            </div>
            <div className="flex flex-col gap-1">
              <Label htmlFor="sw-pattern">{t('admin.stopWords.pattern')}</Label>
              <Input id="sw-pattern" required maxLength={255} value={pattern} placeholder={kind === 'domain' ? 'example.com' : t('admin.stopWords.wordHint')} onChange={(e) => setPattern(e.target.value)} />
            </div>
            <div className="flex flex-col gap-1">
              <Label htmlFor="sw-note">{t('admin.stopWords.note')}</Label>
              <Input id="sw-note" maxLength={255} value={note} onChange={(e) => setNote(e.target.value)} />
            </div>
          </div>
          <Button type="submit" className="w-fit" disabled={add.isPending || !pattern.trim()}>
            {t('admin.stopWords.add')}
          </Button>
        </form>
      </CardContent>
    </Card>
  )
}

function TestTool() {
  const { t } = useTranslation()
  const test = useTestStopWords()
  const [html, setHtml] = useState('')
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('admin.stopWords.testTitle')}</CardTitle>
        <CardDescription>{t('admin.stopWords.testHint')}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <textarea
          aria-label={t('admin.stopWords.testTitle')}
          className="min-h-20 w-full rounded-md border border-input bg-transparent px-3 py-2 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
          value={html}
          onChange={(e) => setHtml(e.target.value)}
        />
        <Button variant="outline" className="w-fit" disabled={test.isPending || !html.trim()} onClick={() => test.mutate(html)}>
          {t('admin.stopWords.test')}
        </Button>
        {test.error && <Alert>{errorMessage(t, test.error)}</Alert>}
        {test.data && (test.data.hit ? <Alert>{t('admin.stopWords.hit', { word: test.data.hit.pattern })}</Alert> : <Alert variant="info">{t('admin.stopWords.clean')}</Alert>)}
      </CardContent>
    </Card>
  )
}

export function StopWordsPage() {
  const { t } = useTranslation()
  const words = useStopWords()
  const remove = useRemoveStopWord()
  const rows = words.data ?? []
  return (
    <div className="flex flex-col gap-4">
      <AddForm />
      {words.error && <Alert>{errorMessage(t, words.error)}</Alert>}
      {remove.error && <Alert>{errorMessage(t, remove.error)}</Alert>}
      {words.isPending ? (
        <Loader2 className="size-4 animate-spin" aria-label={t('common.loading')} />
      ) : rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">{t('admin.stopWords.none')}</p>
      ) : (
        <div className="overflow-x-auto rounded-xl border">
          <table className="w-full text-sm">
            <thead className="bg-muted/50 text-left text-xs text-muted-foreground">
              <tr>
                <th className="px-3 py-2 font-medium">{t('admin.stopWords.pattern')}</th>
                <th className="px-3 py-2 font-medium">{t('admin.stopWords.kind')}</th>
                <th className="px-3 py-2 font-medium">{t('admin.stopWords.note')}</th>
                <th className="px-3 py-2 font-medium">{t('admin.stopWords.added')}</th>
                <th className="px-3 py-2" />
              </tr>
            </thead>
            <tbody className="divide-y">
              {rows.map((w) => (
                <tr key={w.id}>
                  <td className="px-3 py-2 font-mono">{w.pattern}</td>
                  <td className="px-3 py-2">
                    <Badge variant={w.kind === 'domain' ? 'warning' : 'default'}>{t(`admin.stopWords.${w.kind}`)}</Badge>
                  </td>
                  <td className="px-3 py-2 text-muted-foreground">{w.note ?? '—'}</td>
                  <td className="px-3 py-2 whitespace-nowrap text-muted-foreground">
                    {formatDateTime(w.created_at)}
                    {w.created_by_email && <span className="block text-xs">{w.created_by_email}</span>}
                  </td>
                  <td className="px-3 py-2 text-right">
                    <Button
                      variant="ghost"
                      size="sm"
                      disabled={remove.isPending}
                      aria-label={t('admin.stopWords.remove', { word: w.pattern })}
                      onClick={() => window.confirm(t('admin.stopWords.removeConfirm', { word: w.pattern })) && remove.mutate(w.id)}
                    >
                      <Trash2 />
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <TestTool />
    </div>
  )
}
