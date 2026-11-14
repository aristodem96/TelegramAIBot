import { ArrowDown, ArrowUp, Plus, Trash2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { useTemplates } from '@/pages/ai/queries'
import { useAccounts } from '@/pages/accounts/queries'
import { StatusBadge } from '@/pages/accounts/StatusBadges'
import { accountTitle } from '@/pages/accounts/state'
import { usePosts } from '@/pages/posts/queries'

import { Choices, Field } from './fields'
import type { FormPost, FormState } from './state'

export type StepProps = { form: FormState; set: (patch: Partial<FormState>) => void }

export function BasicsStep({ form, set }: StepProps) {
  const { t } = useTranslation()
  return (
    <div className="flex flex-col gap-6">
      <Field label={t('campaignForm.name')} htmlFor="c-name" hint={t('campaignForm.nameHint')}>
        <Input id="c-name" maxLength={255} value={form.name} onChange={(e) => set({ name: e.target.value })} autoFocus />
      </Field>
      <div className="flex flex-col gap-2">
        <p className="text-sm font-medium">{t('campaignForm.targetMode')}</p>
        <Choices
          name={t('campaignForm.targetMode')}
          value={form.targetMode}
          onChange={(targetMode) => set({ targetMode, targets: targetMode === 'direct' ? [] : form.targets.filter((x) => targetMode === 'mixed' || (targetMode === 'channels') === (x.type === 'channel')) })}
          options={(['groups', 'channels', 'mixed', 'direct'] as const).map((v) => ({ value: v, label: t(`campaignForm.modes.${v}`), hint: t(`campaignForm.modes.${v}Hint`) }))}
        />
      </div>
    </div>
  )
}

const POSTS_PAGE = 20

export function ContentStep({ form, set }: StepProps) {
  const { t } = useTranslation()
  const [search, setSearch] = useState('')
  const [q, setQ] = useState('')
  const [page, setPage] = useState(0)
  useEffect(() => {
    const id = setTimeout(() => {
      setQ(search.trim())
      setPage(0)
    }, 300)
    return () => clearTimeout(id)
  }, [search])
  const list = usePosts({ q: q || undefined, limit: POSTS_PAGE, offset: page * POSTS_PAGE })
  const templates = useTemplates()
  const picked = new Set(form.posts.map((p) => p.id))

  function add(p: { id: number; title: string | null; text_preview: string }) {
    set({ posts: [...form.posts, { id: p.id, title: p.title, preview: p.text_preview }] })
  }
  function move(i: number, by: -1 | 1) {
    const next = [...form.posts]
    const [item] = next.splice(i, 1)
    next.splice(i + by, 0, item)
    set({ posts: next })
  }
  const label = (p: FormPost) => p.title || p.preview.split('\n')[0] || `#${p.id}`
  const total = list.data?.total ?? 0

  return (
    <div className="flex flex-col gap-6">
      <Choices
        name={t('campaignForm.content')}
        value={form.contentMode}
        onChange={(contentMode) => set({ contentMode })}
        options={[
          { value: 'posts', label: t('campaignForm.contentPosts'), hint: t('campaignForm.contentPostsHint') },
          { value: 'ai', label: t('campaignForm.contentAi'), hint: t('campaignForm.contentAiHint') },
        ]}
      />

      {form.contentMode === 'posts' ? (
        <div className="grid gap-4 lg:grid-cols-2">
          <div className="flex flex-col gap-2">
            <h3 className="text-sm font-medium">{t('campaignForm.yourPosts')}</h3>
            <Input type="search" aria-label={t('posts.search')} placeholder={t('posts.search')} value={search} onChange={(e) => setSearch(e.target.value)} />
            <ul className="max-h-80 divide-y overflow-y-auto rounded-md border">
              {list.data?.items.map((p) => (
                <li key={p.id} className="flex items-center gap-2 p-2 text-sm">
                  <div className="min-w-0 flex-1">
                    <p className="truncate font-medium">{p.title || p.text_preview.split('\n')[0] || `#${p.id}`}</p>
                    <p className="truncate text-xs text-muted-foreground">{p.text_preview}</p>
                  </div>
                  <Button type="button" size="sm" variant="outline" disabled={picked.has(p.id) || p.is_blocked} onClick={() => add(p)} aria-label={`${t('campaignForm.addPost')}: ${p.title || p.id}`}>
                    <Plus />
                  </Button>
                </li>
              ))}
              {list.data && list.data.items.length === 0 && <li className="p-3 text-sm text-muted-foreground">{t('posts.nothingFound')}</li>}
            </ul>
            {total > POSTS_PAGE && (
              <div className="flex justify-end gap-2">
                <Button type="button" variant="outline" size="sm" disabled={page === 0} onClick={() => setPage(page - 1)}>
                  {t('common.back')}
                </Button>
                <Button type="button" variant="outline" size="sm" disabled={(page + 1) * POSTS_PAGE >= total} onClick={() => setPage(page + 1)}>
                  {t('common.next')}
                </Button>
              </div>
            )}
          </div>
          <div className="flex flex-col gap-2">
            <h3 className="text-sm font-medium">{t('campaignForm.chosenPosts', { count: form.posts.length })}</h3>
            {form.posts.length === 0 ? (
              <p className="text-sm text-muted-foreground">{t('campaignForm.noPostsYet')}</p>
            ) : (
              <ol className="divide-y rounded-md border">
                {form.posts.map((p, i) => (
                  <li key={p.id} className="flex items-center gap-1 p-2 text-sm">
                    <span className="w-6 text-center text-xs text-muted-foreground">{i + 1}</span>
                    <span className="min-w-0 flex-1 truncate">{label(p)}</span>
                    <Button type="button" variant="ghost" size="icon" aria-label={t('editor.moveUp')} disabled={i === 0} onClick={() => move(i, -1)}>
                      <ArrowUp />
                    </Button>
                    <Button type="button" variant="ghost" size="icon" aria-label={t('editor.moveDown')} disabled={i === form.posts.length - 1} onClick={() => move(i, 1)}>
                      <ArrowDown />
                    </Button>
                    <Button type="button" variant="ghost" size="icon" aria-label={`${t('campaignForm.removePost')}: ${label(p)}`} onClick={() => set({ posts: form.posts.filter((x) => x.id !== p.id) })}>
                      <Trash2 />
                    </Button>
                  </li>
                ))}
              </ol>
            )}
            {form.posts.length > 1 && (
              <Field label={t('campaignForm.rotation')}>
                <Select aria-label={t('campaignForm.rotation')} value={form.postRotation} onChange={(e) => set({ postRotation: e.target.value as FormState['postRotation'] })}>
                  <option value="sequential">{t('campaignForm.rotations.sequential')}</option>
                  <option value="random">{t('campaignForm.rotations.random')}</option>
                </Select>
              </Field>
            )}
          </div>
        </div>
      ) : (
        <div className="flex flex-col gap-4">
          <Field label={t('ai.template')} htmlFor="c-template" hint={t('campaignForm.templateHint')}>
            <Select id="c-template" value={form.aiTemplateId ?? ''} onChange={(e) => set({ aiTemplateId: e.target.value ? Number(e.target.value) : null })}>
              <option value="">{t('campaignForm.pickTemplate')}</option>
              {templates.data?.map((x) => (
                <option key={x.id} value={x.id}>
                  {x.name}
                </option>
              ))}
            </Select>
          </Field>
          {templates.data && templates.data.length === 0 && <p className="text-sm text-muted-foreground">{t('campaignForm.noTemplates')}</p>}
          <div className="flex flex-col gap-2">
            <p className="text-sm font-medium">{t('campaignForm.aiMode')}</p>
            <Choices
              name={t('campaignForm.aiMode')}
              value={form.aiMode}
              onChange={(aiMode) => set({ aiMode })}
              options={[
                { value: 'approval', label: t('campaignForm.aiApproval'), hint: t('campaignForm.aiApprovalHint') },
                { value: 'auto', label: t('campaignForm.aiAuto'), hint: t('campaignForm.aiAutoHint') },
              ]}
            />
          </div>
          <Field label={t('campaignForm.aiBuffer')} htmlFor="c-buffer" hint={t('campaignForm.aiBufferHint')} className="max-w-48">
            <Input id="c-buffer" type="number" min={1} max={10} value={form.aiBuffer} onChange={(e) => set({ aiBuffer: e.target.value })} />
          </Field>
        </div>
      )}
    </div>
  )
}

export function AccountsStep({ form, set }: StepProps) {
  const { t } = useTranslation()
  const accounts = useAccounts({ limit: 200, offset: 0 }, false)
  const items = accounts.data?.items ?? []
  const usable = items.filter((a) => a.status !== 'dead' && a.status !== 'disconnected')
  const picked = new Set(form.accountIds)

  function toggle(id: number) {
    const next = new Set(picked)
    if (!next.delete(id)) next.add(id)
    const ids = [...next]
    // A fixed sender that left the campaign no longer makes sense.
    set({ accountIds: ids, targets: form.targets.map((x) => (x.accountId !== null && !next.has(x.accountId) ? { ...x, accountId: null } : x)) })
  }

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-muted-foreground">{t('campaignForm.accountsHint')}</p>
        <div className="flex gap-2">
          <Button type="button" variant="outline" size="sm" onClick={() => set({ accountIds: usable.map((a) => a.id) })}>
            {t('joining.pickAll')}
          </Button>
          <Button type="button" variant="ghost" size="sm" onClick={() => set({ accountIds: [], targets: form.targets.map((x) => ({ ...x, accountId: null })) })}>
            {t('accounts.clearSelection')}
          </Button>
        </div>
      </div>
      {accounts.data && items.length === 0 && <p className="text-sm text-muted-foreground">{t('accounts.empty')}</p>}
      <ul className="grid gap-2 sm:grid-cols-2">
        {items.map((a) => {
          const off = a.status === 'dead' || a.status === 'disconnected'
          return (
            <li key={a.id}>
              <label className={`flex items-center gap-3 rounded-lg border p-3 text-sm ${off ? 'opacity-50' : picked.has(a.id) ? 'border-primary bg-primary/5' : ''}`}>
                <Checkbox checked={picked.has(a.id)} disabled={off} onChange={() => toggle(a.id)} />
                <span className="min-w-0 flex-1 truncate font-medium">{accountTitle(a)}</span>
                {a.is_premium && <Badge variant="warning">Premium</Badge>}
                <StatusBadge account={a} />
              </label>
            </li>
          )
        })}
      </ul>
      <p className="text-xs text-muted-foreground">{t('campaignForm.accountsChosen', { count: form.accountIds.length })}</p>
    </div>
  )
}

