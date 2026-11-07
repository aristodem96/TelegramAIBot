import { Loader2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router-dom'

import { errorMessage } from '@/api/errors'
import { AccountPicker } from '@/components/AccountPicker'
import { useAuth } from '@/auth/store'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'

import { GroupFields } from './GroupFields'
import { useCreateGroup } from './queries'
import { emptyGroupForm, formProblems, toFields, type GroupForm } from './state'

/** Pick the accounts and the settings; the group starts paused so it can be checked before the first message. */
export function NewGroupPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { user } = useAuth()
  const [form, setForm] = useState<GroupForm>(() => emptyGroupForm(user?.timezone ?? 'UTC'))
  const [picked, setPicked] = useState<Set<number>>(new Set())
  const create = useCreateGroup()
  const valid = formProblems(form).length === 0 && picked.size > 0

  function submit() {
    const f = toFields(form)
    create.mutate(
      { ...f, language: f.language, account_ids: [...picked] },
      { onSuccess: (group) => navigate(`/interaction/${group.id}`) },
    )
  }

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-2">
        <Link to="/interaction" className="text-sm text-muted-foreground hover:underline">
          ← {t('interaction.back')}
        </Link>
        <h1 className="text-2xl font-semibold">{t('interaction.newTitle')}</h1>
      </div>
      <Card>
        <CardHeader>
          <CardTitle>{t('interaction.accounts')}</CardTitle>
          <CardDescription>{t('interaction.accountsHint')}</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-2">
          <AccountPicker value={picked} onChange={setPicked} />
          {picked.size === 1 && <p className="text-xs text-amber-700 dark:text-amber-300">{t('interaction.needTwo')}</p>}
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle>{t('interaction.settings')}</CardTitle>
        </CardHeader>
        <CardContent>
          <GroupFields form={form} onChange={(patch) => setForm({ ...form, ...patch })} />
        </CardContent>
      </Card>
      {create.error && <Alert>{errorMessage(t, create.error)}</Alert>}
      <div className="flex justify-end">
        <Button disabled={!valid || create.isPending} onClick={submit}>
          {create.isPending && <Loader2 className="animate-spin" />}
          {t('interaction.create')}
        </Button>
      </div>
    </div>
  )
}
