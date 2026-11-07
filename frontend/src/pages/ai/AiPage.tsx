import { useTranslation } from 'react-i18next'

import { EmojiCard } from './EmojiCard'
import { GeneratorCard } from './GeneratorCard'
import { TemplatesCard } from './TemplatesCard'
import { UsageCard } from './UsageCard'

export function AiPage() {
  const { t } = useTranslation()
  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-2xl font-semibold">{t('nav.ai')}</h1>
      <GeneratorCard />
      <TemplatesCard />
      <EmojiCard />
      <UsageCard />
    </div>
  )
}
