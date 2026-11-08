import { TriangleAlert } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import { countryFlag, countryName } from '@/lib/country'

type Place = { phone_country: string | null; login_country: string | null; login_country_code: string | null }

/** Where a session logs in from. Telegram writes "City, Country" in English: the country is translated when it was
 * recognised, the city stays as it is. */
export function loginPlace(place: Place, language: string): string | null {
  if (!place.login_country_code) return place.login_country
  const raw = place.login_country ?? ''
  const city = raw.includes(',') ? raw.slice(0, raw.lastIndexOf(',')).trim() : ''
  const country = countryName(place.login_country_code, language)
  return city ? `${city}, ${country}` : country
}

/** True when the account logs in from another country than the one of its number (Telegram may restrict it). */
export function countryMismatch(place: Place): boolean {
  return !!place.phone_country && !!place.login_country_code && place.phone_country !== place.login_country_code
}

/** Flag and name of the phone country, with a warning when the account logs in from elsewhere. */
export function CountryMark({ place, compact = false }: { place: Place; compact?: boolean }) {
  const { t, i18n } = useTranslation()
  const name = place.phone_country ? countryName(place.phone_country, i18n.language) : null
  const mismatch = countryMismatch(place)
  const login = loginPlace(place, i18n.language)
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
      {name ? (
        <span title={name}>
          <span aria-hidden>{countryFlag(place.phone_country)}</span> {!compact && name}
          {compact && <span className="sr-only">{name}</span>}
        </span>
      ) : (
        <span className="text-muted-foreground">{t('country.unknown')}</span>
      )}
      {mismatch && (
        <span title={t('country.mismatch', { country: login })} className="text-amber-500">
          <TriangleAlert className="size-4" aria-label={t('country.mismatch', { country: login })} />
        </span>
      )}
    </span>
  )
}
