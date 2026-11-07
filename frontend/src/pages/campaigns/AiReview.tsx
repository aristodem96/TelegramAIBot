import { Check, ExternalLink, Loader2, Sparkles, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { Alert } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Preview } from '@/pages/posts/Preview'

import { useAiPosts, useGenerateAiPosts, useReviewAiPosts, type CampaignDetail } from './queries'

/** AI posts of a campaign waiting for approval: look, approve, reject or edit; make more right away. */
export function AiReview({ campaign }: { campaign: CampaignDetail }) {
  const { t } = useTranslation()
  const pending = useAiPosts(campaign.id, 'pending')
  const review = useReviewAiPosts(campaign.id)
  const generate = useGenerateAiPosts(campaign.id)
  const ai = campaign.ai
  const items = pending.data?.items ?? []

  if (!ai) return null
  return (
    <Card id="review">
      <CardHeader className="flex-row flex-wrap items-start justify-between gap-3">
        <div className="flex flex-col gap-1.5">
          <CardTitle>{t('campaignView.aiTitle')}</CardTitle>
          <CardDescription>
            {t('campaignView.aiState', { template: ai.template_name ?? '—', ready: ai.ready, pending: ai.pending })}
          </CardDescription>
        </div>
        <div className="flex flex-wrap gap-2">
          {items.length > 1 && (
            <Button type="button" size="sm" variant="secondary" disabled={review.isPending} onClick={() => review.mutate({ post_ids: items.map((p) => p.id), action: 'approve' })}>
              <Check />
              {t('campaignView.approveAll')}
            </Button>
          )}
          <Button type="button" size="sm" variant="outline" disabled={generate.isPending} onClick={() => generate.mutate()}>
            {generate.isPending ? <Loader2 className="animate-spin" /> : <Sparkles />}
            {t('campaignView.generateNow')}
          </Button>
        </div>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {generate.data && (
          <p role="status" className="text-sm text-primary">
            {generate.data.created > 0 ? t('campaignView.generated', { count: generate.data.created }) : t('campaignView.bufferFull')}
          </p>
        )}
        {(generate.error || review.error || pending.error) && <Alert>{errorMessage(t, generate.error ?? review.error ?? pending.error)}</Alert>}
        {campaign.ai_mode === 'auto' && <p className="text-sm text-muted-foreground">{t('campaignView.aiAutoNote')}</p>}
        {pending.isPending ? (
          <Loader2 className="size-4 animate-spin" />
        ) : items.length === 0 ? (
          <p className="text-sm text-muted-foreground">{t('campaignView.nothingToReview')}</p>
        ) : (
          <div className="grid gap-3 lg:grid-cols-2">
            {items.map((p) => (
              <div key={p.id} className="flex flex-col gap-2 rounded-lg border p-3">
                <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                  <span>{t('editor.length', { count: p.length })}</span>
                  {p.has_premium_content && <Badge variant="warning">Premium</Badge>}
                </div>
                <Preview report={p} media={[]} />
                <div className="flex flex-wrap gap-2">
                  <Button type="button" size="sm" disabled={review.isPending} onClick={() => review.mutate({ post_ids: [p.id], action: 'approve' })}>
                    <Check />
                    {t('campaignView.approve')}
                  </Button>
                  <Button type="button" size="sm" variant="outline" disabled={review.isPending} onClick={() => review.mutate({ post_ids: [p.id], action: 'reject' })}>
                    <X />
                    {t('campaignView.reject')}
                  </Button>
                  <Button asChild size="sm" variant="ghost">
                    <Link to={`/posts/${p.id}`}>
                      <ExternalLink />
                      {t('campaignView.editPost')}
                    </Link>
                  </Button>
                </div>
              </div>
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  )
}
