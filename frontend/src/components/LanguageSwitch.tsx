import { Languages } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { LANGUAGES, type LanguageCode, setLanguage } from '@/i18n'

export function LanguageSwitch() {
  const { t, i18n } = useTranslation()
  return (
    <label className="relative inline-flex items-center">
      <span className="sr-only">{t('common.language')}</span>
      <Languages className="pointer-events-none absolute left-2.5 size-4 text-muted-foreground" aria-hidden />
      <select
        value={i18n.language}
        onChange={(e) => void setLanguage(e.target.value as LanguageCode)}
        className="h-9 cursor-pointer appearance-none rounded-md border border-input bg-transparent pr-3 pl-8 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        {LANGUAGES.map((l) => (
          <option key={l.code} value={l.code} className="bg-background text-foreground">
            {l.label}
          </option>
        ))}
      </select>
    </label>
  )
}
