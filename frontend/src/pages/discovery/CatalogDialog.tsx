import { Loader2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router-dom'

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
import { Input } from '@/components/ui/input'

import { useAddToCatalog } from './queries'

type Props = {
  searchId: number
  candidateIds: number[]
  topic: string
  open: boolean
  onOpenChange: (open: boolean) => void
  onDone: () => void
}

/** Admins (9.31e): the chosen groups become hidden catalog entries under a catalog topic (publish them in the admin). */
export function CatalogDialog({ searchId, candidateIds, topic, open, onOpenChange, onDone }: Props) {
  const { t } = useTranslation()
  const { fromSearch } = useAddToCatalog()
  const [catalogTopic, setCatalogTopic] = useState(topic.slice(0, 64))

  function confirm() {
    fromSearch.mutate(
      { search_id: searchId, candidate_ids: candidateIds, topic: catalogTopic.trim() || null },
      { onSuccess: () => (onOpenChange(false), onDone()) },
    )
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t('discovery.catalog.title')}</DialogTitle>
          <DialogDescription>{t('discovery.catalog.description', { count: candidateIds.length })}</DialogDescription>
        </DialogHeader>
        <label className="flex flex-col gap-1 text-sm">
          <span className="font-medium">{t('discovery.catalog.topic')}</span>
          <Input value={catalogTopic} maxLength={64} aria-label={t('discovery.catalog.topic')} onChange={(e) => setCatalogTopic(e.target.value)} />
          <span className="text-xs text-muted-foreground">{t('discovery.catalog.topicHint')}</span>
        </label>
        {fromSearch.error && <Alert>{errorMessage(t, fromSearch.error)}</Alert>}
        <DialogFooter>
          <Button variant="outline" asChild>
            <Link to="/admin/catalog">{t('discovery.catalog.open')}</Link>
          </Button>
          <Button disabled={fromSearch.isPending} onClick={confirm}>
            {fromSearch.isPending && <Loader2 className="animate-spin" />}
            {t('discovery.catalog.confirm')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
