import { useTranslation } from 'react-i18next'

import { NewJoin } from './NewJoin'
import { Tasks } from './Tasks'

export function JoiningPage() {
  const { t } = useTranslation()
  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-2xl font-semibold">{t('nav.joining')}</h1>
      <NewJoin />
      <Tasks />
    </div>
  )
}
