import i18n from 'i18next'
import { initReactI18next } from 'react-i18next'

import en from './locales/en.json'
import ru from './locales/ru.json'
import uk from './locales/uk.json'

export const LANGUAGES = [
  { code: 'uk', label: 'Українська' },
  { code: 'en', label: 'English' },
  { code: 'ru', label: 'Русский' },
] as const
export type LanguageCode = (typeof LANGUAGES)[number]['code']

const STORAGE_KEY = 'language'

function safeGet(): string | null {
  try {
    return localStorage.getItem(STORAGE_KEY)
  } catch {
    return null
  }
}

/** Saved choice, else the first of the browser's preferred languages that the site has (uk / en / ru), else Ukrainian
 * (the default of the product). */
export function detectLanguage(): LanguageCode {
  const codes = LANGUAGES.map((l) => l.code) as string[]
  const saved = safeGet()
  if (saved && codes.includes(saved)) return saved as LanguageCode
  if (typeof navigator !== 'undefined') {
    const preferred = navigator.languages?.length ? navigator.languages : [navigator.language]
    for (const tag of preferred) {
      const code = (tag ?? '').slice(0, 2).toLowerCase()
      if (codes.includes(code)) return code as LanguageCode
    }
  }
  return 'uk'
}

export function setLanguage(code: LanguageCode) {
  try {
    localStorage.setItem(STORAGE_KEY, code)
  } catch {
    /* private mode: the choice just is not remembered */
  }
  document.documentElement.lang = code
  return i18n.changeLanguage(code)
}

void i18n.use(initReactI18next).init({
  resources: { uk: { translation: uk }, en: { translation: en }, ru: { translation: ru } },
  lng: detectLanguage(),
  fallbackLng: 'uk',
  interpolation: { escapeValue: false },
})
if (typeof document !== 'undefined') document.documentElement.lang = i18n.language

export default i18n
