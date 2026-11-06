import { Monitor, Moon, Sun } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { getTheme, setTheme, type Theme } from '@/lib/theme'

const ORDER: Theme[] = ['light', 'dark', 'system']
const ICONS = { light: Sun, dark: Moon, system: Monitor }

/** One button cycling light → dark → system. */
export function ThemeToggle() {
  const { t } = useTranslation()
  const [theme, setCurrent] = useState<Theme>(getTheme)
  const Icon = ICONS[theme]
  const label = t(`common.theme${theme[0].toUpperCase()}${theme.slice(1)}`)
  return (
    <Button
      variant="ghost"
      size="icon"
      className="size-9"
      title={`${t('common.theme')}: ${label}`}
      aria-label={`${t('common.theme')}: ${label}`}
      onClick={() => {
        const next = ORDER[(ORDER.indexOf(theme) + 1) % ORDER.length]
        setTheme(next)
        setCurrent(next)
      }}
    >
      <Icon />
    </Button>
  )
}
