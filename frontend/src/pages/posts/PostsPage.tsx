import { Crown, Download, Image as ImageIcon, Loader2, Plus } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { formatRelative } from '@/lib/format'

import { MediaThumb } from './MediaThumb'
import { usePosts, type Post } from './queries'
import { SavedImportDialog } from './SavedImportDialog'
import { SectionTabs } from './SectionTabs'

const PAGE_SIZE = 30

function useDebounced<T>(value: T, delay = 300): T {
  const [debounced, setDebounced] = useState(value)
  useEffect(() => {
    const id = setTimeout(() => setDebounced(value), delay)
    return () => clearTimeout(id)
  }, [value, delay])
  return debounced
}

function PostRow({ post }: { post: Post }) {
  const { t } = useTranslation()
  const first = post.media[0]
  return (
    <Card className="flex gap-3 p-3 hover:bg-accent/40">
      {first ? (
        <MediaThumb id={first.media_id} kind={first.type} name={first.filename} className="size-16" />
      ) : (
        <div className="flex size-16 shrink-0 items-center justify-center rounded-md bg-muted text-xs text-muted-foreground" aria-hidden>
          Aa
        </div>
      )}
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <Link to={`/posts/${post.id}`} className="truncate font-medium after:absolute after:inset-0 hover:underline">
          {post.title || post.text_preview.split('\n')[0] || t('posts.noTitle')}
        </Link>
        <p className="line-clamp-2 text-sm text-muted-foreground">{post.text_preview || '—'}</p>
        <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
          {post.has_premium_content && (
            <Badge variant="warning">
              <Crown className="size-3" />
              Premium
            </Badge>
          )}
          {post.media.length > 0 && (
            <Badge variant="muted">
              <ImageIcon className="size-3" />
              {post.media.length}
            </Badge>
          )}
          {post.source !== 'editor' && <Badge variant="muted">{t(`posts.source.${post.source}`)}</Badge>}
          {post.is_blocked && (
            <Badge variant="danger" title={post.blocked_reason ?? undefined}>
              {t('posts.blocked')}
            </Badge>
          )}
          <span>{t('posts.length', { count: post.text_length })}</span>
          <span>· {formatRelative(post.updated_at)}</span>
        </div>
      </div>
    </Card>
  )
}

export function PostsPage() {
  const { t } = useTranslation()
  const [search, setSearch] = useState('')
  const [source, setSource] = useState('')
  const [media, setMedia] = useState('')
  const [premium, setPremium] = useState('')
  const [page, setPage] = useState(0)
  const [importing, setImporting] = useState(false)
  const q = useDebounced(search.trim())

  const filters = useMemo(
    () => ({
      q: q || undefined,
      source: (source || undefined) as Post['source'] | undefined,
      has_media: media === '' ? undefined : media === 'yes',
      premium: premium === '' ? undefined : premium === 'yes',
      limit: PAGE_SIZE,
      offset: page * PAGE_SIZE,
    }),
    [q, source, media, premium, page],
  )
  const list = usePosts(filters)
  const items = list.data?.items ?? []
  const total = list.data?.total ?? 0
  const anyFilter = Boolean(q || source || media || premium)
  const reset = (set: (v: string) => void) => (e: { target: { value: string } }) => {
    set(e.target.value)
    setPage(0)
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold">{t('nav.posts')}</h1>
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" onClick={() => setImporting(true)}>
            <Download />
            {t('posts.importSaved')}
          </Button>
          <Button asChild>
            <Link to="/posts/new">
              <Plus />
              {t('posts.new')}
            </Link>
          </Button>
        </div>
      </div>
      <SectionTabs />

      <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        <Input type="search" className="lg:col-span-1" placeholder={t('posts.search')} aria-label={t('posts.search')} value={search} onChange={reset(setSearch)} />
        <Select aria-label={t('posts.sourceFilter')} value={source} onChange={reset(setSource)}>
          <option value="">{t('posts.anySource')}</option>
          {(['editor', 'import', 'ai'] as const).map((s) => (
            <option key={s} value={s}>
              {t(`posts.source.${s}`)}
            </option>
          ))}
        </Select>
        <Select aria-label={t('posts.mediaFilter')} value={media} onChange={reset(setMedia)}>
          <option value="">{t('posts.anyMedia')}</option>
          <option value="yes">{t('posts.withMedia')}</option>
          <option value="no">{t('posts.withoutMedia')}</option>
        </Select>
        <Select aria-label={t('posts.premiumFilter')} value={premium} onChange={reset(setPremium)}>
          <option value="">{t('posts.anyPremium')}</option>
          <option value="yes">{t('posts.withPremium')}</option>
          <option value="no">{t('posts.withoutPremium')}</option>
        </Select>
      </div>

      {list.error && <Alert>{errorMessage(t, list.error)}</Alert>}
      {list.isPending ? (
        <div className="flex items-center gap-2 text-sm text-muted-foreground" role="status">
          <Loader2 className="size-4 animate-spin" />
          {t('common.loading')}
        </div>
      ) : items.length === 0 ? (
        <Card className="flex flex-col items-center gap-2 p-10 text-center">
          <p className="font-medium">{anyFilter ? t('posts.nothingFound') : t('posts.empty')}</p>
          {!anyFilter && <p className="text-sm text-muted-foreground">{t('posts.emptyHint')}</p>}
        </Card>
      ) : (
        <div className="flex flex-col gap-2">
          {items.map((p) => (
            <div key={p.id} className="relative">
              <PostRow post={p} />
            </div>
          ))}
        </div>
      )}

      {total > PAGE_SIZE && (
        <div className="flex items-center justify-between text-sm">
          <span className="text-muted-foreground">
            {t('accounts.range', { from: page * PAGE_SIZE + 1, to: page * PAGE_SIZE + items.length, total })}
          </span>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" disabled={page === 0} onClick={() => setPage(page - 1)}>
              {t('common.back')}
            </Button>
            <Button variant="outline" size="sm" disabled={(page + 1) * PAGE_SIZE >= total} onClick={() => setPage(page + 1)}>
              {t('common.next')}
            </Button>
          </div>
        </div>
      )}

      {importing && <SavedImportDialog open onOpenChange={(o) => !o && setImporting(false)} />}
    </div>
  )
}
