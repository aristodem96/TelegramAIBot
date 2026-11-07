import { Loader2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { ApiError, errorMessage } from '@/api/errors'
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

import { useDeletePost, type Post } from './queries'

/** Deleting a post; if it was published, the history goes with it only after an explicit second confirmation. */
export function DeletePostDialog({ post, open, onOpenChange, onDone }: { post: Pick<Post, 'id' | 'title'>; open: boolean; onOpenChange: (open: boolean) => void; onDone: () => void }) {
  const { t } = useTranslation()
  const remove = useDeletePost()
  const [withHistory, setWithHistory] = useState(false)
  const hasHistory = remove.error instanceof ApiError && remove.error.code === 'POST_HAS_HISTORY'

  function confirm(history: boolean) {
    setWithHistory(history)
    remove.mutate({ id: post.id, withHistory: history }, { onSuccess: () => { onOpenChange(false); onDone() } })
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{t('posts.deleteTitle', { name: post.title || `#${post.id}` })}</DialogTitle>
          <DialogDescription>{hasHistory ? t('posts.deleteHistory', { count: remove.error instanceof ApiError ? Number(remove.error.params.count ?? 0) : 0 }) : t('posts.deleteText')}</DialogDescription>
        </DialogHeader>
        {remove.error && !hasHistory && <Alert>{errorMessage(t, remove.error)}</Alert>}
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            {t('common.cancel')}
          </Button>
          <Button variant="destructive" disabled={remove.isPending} onClick={() => confirm(hasHistory || withHistory)}>
            {remove.isPending && <Loader2 className="animate-spin" />}
            {hasHistory ? t('posts.deleteWithHistory') : t('editor.delete')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
