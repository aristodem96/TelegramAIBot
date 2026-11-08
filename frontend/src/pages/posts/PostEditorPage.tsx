import { ArrowDown, ArrowLeft, ArrowUp, CheckCircle2, ImagePlus, Loader2, Save, Trash2, XCircle } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'

import { AiEditPanel } from '@/pages/ai/AiEditPanel'

import { DeletePostDialog } from './DeletePostDialog'
import { HtmlEditor } from './HtmlEditor'
import { IssueList } from './IssueList'
import { MediaPicker } from './MediaPicker'
import { MediaThumb } from './MediaThumb'
import { Preview } from './Preview'
import { SendPanel } from './SendPanel'
import { useDraftReport, useEmoji, usePost, useSavePost, type PostDetail, type PostMedia, type ValidationVerdict } from './queries'
import { formatBytes, MAX_MEDIA } from './state'

function useDebounced<T>(value: T, delay = 500): T {
  const [debounced, setDebounced] = useState(value)
  useEffect(() => {
    const id = setTimeout(() => setDebounced(value), delay)
    return () => clearTimeout(id)
  }, [value, delay])
  return debounced
}

function Verdict({ label, hint, verdict }: { label: string; hint: string; verdict: ValidationVerdict | null | undefined }) {
  const { t } = useTranslation()
  return (
    <div className="flex flex-col gap-1.5 rounded-md border p-3">
      <div className="flex items-center justify-between gap-2">
        <p className="text-sm font-medium">{label}</p>
        {verdict &&
          (verdict.ok ? (
            <Badge variant="success">
              <CheckCircle2 className="size-3" />
              {t('editor.fits')}
            </Badge>
          ) : (
            <Badge variant="danger">
              <XCircle className="size-3" />
              {t('editor.doesNotFit')}
            </Badge>
          ))}
      </div>
      <p className="text-xs text-muted-foreground">{hint}</p>
      {verdict && <IssueList issues={verdict.issues} />}
    </div>
  )
}

type Initial = { title: string; html: string; media: PostMedia[]; fallback: boolean }

const initialOf = (post: PostDetail | undefined): Initial => ({
  title: post?.title ?? '',
  html: post?.html ?? '',
  media: post?.media ?? [],
  fallback: post?.premium_fallback ?? false,
})

function Editor({ post }: { post: PostDetail | undefined }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const saved = initialOf(post)
  const [title, setTitle] = useState(saved.title)
  const [html, setHtml] = useState(saved.html)
  const [media, setMedia] = useState<PostMedia[]>(saved.media)
  const [fallback, setFallback] = useState(saved.fallback)
  const [picker, setPicker] = useState(false)
  const [removing, setRemoving] = useState(false)
  const [justSaved, setJustSaved] = useState(false)
  const save = useSavePost(post?.id ?? null)
  const emoji = useEmoji()

  const mediaIds = media.map((m) => m.media_id)
  const debouncedHtml = useDebounced(html)
  const report = useDraftReport(
    { html: debouncedHtml, media_ids: mediaIds, premium_fallback: fallback },
    debouncedHtml.trim() !== '' || media.length > 0,
  )
  const dirty =
    title !== saved.title ||
    html !== saved.html ||
    fallback !== saved.fallback ||
    mediaIds.join() !== saved.media.map((m) => m.media_id).join()

  function submit() {
    setJustSaved(false)
    save.mutate(
      { html, title: title.trim() || null, media_ids: mediaIds, premium_fallback: fallback, source: 'editor' },
      {
        onSuccess: (p) => {
          setJustSaved(true)
          if (!post) navigate(`/posts/${p.id}`, { replace: true })
        },
      },
    )
  }

  function move(index: number, by: -1 | 1) {
    const next = [...media]
    const [item] = next.splice(index, 1)
    next.splice(index + by, 0, item)
    setMedia(next)
  }

  const data = report.data
  const premiumNote = data?.has_premium_content

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-col gap-3">
        <Link to="/posts" className="flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
          <ArrowLeft className="size-4" />
          {t('editor.back')}
        </Link>
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold">{post ? t('editor.editTitle', { id: post.id }) : t('editor.newTitle')}</h1>
          {post?.source === 'import' && <Badge variant="muted">{t('posts.source.import')}</Badge>}
          {post?.source === 'ai' && <Badge variant="muted">{t('posts.source.ai')}</Badge>}
          {post?.is_blocked && <Badge variant="danger">{t('posts.blocked')}</Badge>}
        </div>
        {post?.is_blocked && post.blocked_reason && <Alert>{t('posts.blockedReason', { reason: post.blocked_reason })}</Alert>}
      </div>

      <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <div className="flex flex-col gap-4">
          <Card>
            <CardContent className="flex flex-col gap-4 pt-6">
              <div className="flex flex-col gap-2">
                <Label htmlFor="post-title">{t('editor.postTitle')}</Label>
                <Input id="post-title" value={title} maxLength={255} placeholder={t('editor.postTitleHint')} onChange={(e) => setTitle(e.target.value)} />
              </div>
              <HtmlEditor value={html} onChange={setHtml} emoji={emoji.data ?? []} />
              <label className="flex items-start gap-2 text-sm">
                <Checkbox className="mt-0.5" checked={fallback} onChange={(e) => setFallback(e.target.checked)} />
                <span>
                  {t('editor.fallback')}
                  <span className="block text-xs text-muted-foreground">{t('editor.fallbackHint')}</span>
                </span>
              </label>
            </CardContent>
          </Card>

          <Card>
            <CardHeader className="flex-row items-start justify-between gap-3">
              <div className="flex flex-col gap-1.5">
                <CardTitle>{t('editor.media')}</CardTitle>
                <CardDescription>{t('editor.mediaHint', { max: MAX_MEDIA })}</CardDescription>
              </div>
              <Button type="button" variant="outline" size="sm" disabled={media.length >= MAX_MEDIA} onClick={() => setPicker(true)}>
                <ImagePlus />
                {t('editor.addMedia')}
              </Button>
            </CardHeader>
            {media.length > 0 && (
              <CardContent>
                <ul className="divide-y">
                  {media.map((m, i) => (
                    <li key={m.media_id} className="flex items-center gap-3 py-2">
                      <MediaThumb id={m.media_id} kind={m.type} name={m.filename} className="size-12" />
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-sm font-medium">{m.filename}</p>
                        <p className="text-xs text-muted-foreground">
                          {t(`media.kinds.${m.type}`)} · {formatBytes(m.size)}
                        </p>
                      </div>
                      <Button type="button" variant="ghost" size="icon" aria-label={t('editor.moveUp')} disabled={i === 0} onClick={() => move(i, -1)}>
                        <ArrowUp />
                      </Button>
                      <Button type="button" variant="ghost" size="icon" aria-label={t('editor.moveDown')} disabled={i === media.length - 1} onClick={() => move(i, 1)}>
                        <ArrowDown />
                      </Button>
                      <Button type="button" variant="ghost" size="icon" aria-label={t('editor.removeMedia')} onClick={() => setMedia(media.filter((x) => x.media_id !== m.media_id))}>
                        <Trash2 />
                      </Button>
                    </li>
                  ))}
                </ul>
                {media.length > 1 && <p className="mt-2 text-xs text-muted-foreground">{t('editor.albumHint')}</p>}
              </CardContent>
            )}
          </Card>

          {save.error && <Alert>{errorMessage(t, save.error)}</Alert>}
          <div className="flex flex-wrap items-center gap-3">
            <Button type="button" disabled={save.isPending || (!dirty && !!post) || (!html.trim() && media.length === 0)} onClick={submit}>
              {save.isPending ? <Loader2 className="animate-spin" /> : <Save />}
              {t('common.save')}
            </Button>
            {post && (
              <Button type="button" variant="destructive" onClick={() => setRemoving(true)}>
                <Trash2 />
                {t('editor.delete')}
              </Button>
            )}
            {justSaved && !dirty && (
              <span role="status" className="text-sm text-primary">
                {t('common.saved')}
              </span>
            )}
            {post && dirty && <span className="text-xs text-muted-foreground">{t('editor.unsaved')}</span>}
          </div>
        </div>

        <div className="flex flex-col gap-4 lg:sticky lg:top-20">
          <Card>
            <CardHeader>
              <CardTitle>{t('editor.preview')}</CardTitle>
              {data && !data.format_errors.length && (
                <CardDescription>{t('editor.length', { count: data.length })}</CardDescription>
              )}
            </CardHeader>
            <CardContent className="flex flex-col gap-3">
              {data && data.format_errors.length > 0 && (
                <Alert>
                  <p className="font-medium">{t('editor.formatErrors')}</p>
                  <ul className="list-disc pl-5">
                    {data.format_errors.map((e) => (
                      <li key={e}>{e}</li>
                    ))}
                  </ul>
                </Alert>
              )}
              <Preview report={data} media={media} />
              {report.error && <Alert>{errorMessage(t, report.error)}</Alert>}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>{t('editor.checks')}</CardTitle>
              <CardDescription>{premiumNote ? t('editor.checksPremiumNote') : t('editor.checksHint')}</CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-3">
              {!data ? (
                <p className="text-sm text-muted-foreground">{t('editor.checksEmpty')}</p>
              ) : data.format_errors.length > 0 ? (
                <p className="text-sm text-muted-foreground">{t('editor.fixFormat')}</p>
              ) : (
                <>
                  <Verdict label={t('editor.regularAccount')} hint={t('editor.regularHint')} verdict={data.regular} />
                  <Verdict label={t('editor.premiumAccount')} hint={t('editor.premiumHint')} verdict={data.premium} />
                </>
              )}
            </CardContent>
          </Card>

          <AiEditPanel html={html} hasMedia={media.length > 0} mediaIds={mediaIds} title={title} onUse={setHtml} />

          {post && <SendPanel postId={post.id} disabled={dirty || post.is_blocked} />}
        </div>
      </div>

      {picker && (
        <MediaPicker
          open
          onOpenChange={(o) => !o && setPicker(false)}
          taken={mediaIds}
          room={MAX_MEDIA - media.length}
          onPick={(items) =>
            setMedia([
              ...media,
              ...items.map((m) => ({ media_id: m.id, type: m.kind, size: m.size, filename: m.filename })),
            ])
          }
        />
      )}
      {removing && post && <DeletePostDialog post={post} open onOpenChange={(o) => !o && setRemoving(false)} onDone={() => navigate('/posts')} />}
    </div>
  )
}

export function PostEditorPage() {
  const { t } = useTranslation()
  const raw = useParams().id
  const id = raw === undefined ? null : Number(raw)
  const post = usePost(id)
  if (id === null) return <Editor post={undefined} />
  if (post.isPending) {
    return (
      <div className="flex items-center gap-2 text-sm text-muted-foreground" role="status">
        <Loader2 className="size-4 animate-spin" />
        {t('common.loading')}
      </div>
    )
  }
  if (post.error || !post.data) {
    return (
      <div className="flex flex-col items-start gap-4">
        <Alert>{errorMessage(t, post.error)}</Alert>
        <Button asChild variant="outline">
          <Link to="/posts">{t('editor.back')}</Link>
        </Button>
      </div>
    )
  }
  // A saved post replaces the form only when another post opens; edits in progress stay.
  return <Editor key={post.data.id} post={post.data} />
}
