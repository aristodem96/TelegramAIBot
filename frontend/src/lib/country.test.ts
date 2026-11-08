import { describe, expect, it } from 'vitest'

import { countryMismatch, loginPlace } from '@/pages/accounts/CountryMark'

import { countryFlag, countryName } from './country'

describe('country', () => {
  it('turns an ISO code into a flag', () => {
    expect(countryFlag('UA')).toBe('🇺🇦')
    expect(countryFlag('de')).toBe('🇩🇪')
    expect(countryFlag(null)).toBe('')
    expect(countryFlag('UKR')).toBe('')
  })

  it('names the country in the interface language', () => {
    expect(countryName('UA', 'en')).toBe('Ukraine')
    expect(countryName('DE', 'uk')).toBe('Німеччина')
    expect(countryName('DE', 'ru')).toBe('Германия')
  })

  it('warns when the account logs in from another country than its number', () => {
    const place = { phone_country: 'UA', login_country: 'Germany', login_country_code: 'DE' }
    expect(countryMismatch(place)).toBe(true)
    expect(loginPlace(place, 'uk')).toBe('Німеччина')
    expect(loginPlace({ ...place, login_country: 'Korosten, Ukraine', login_country_code: 'UA' }, 'uk')).toBe('Korosten, Україна')
    expect(countryMismatch({ ...place, login_country_code: 'UA' })).toBe(false)
    expect(countryMismatch({ ...place, login_country_code: null })).toBe(false) // a name Telegram gave but not recognised
    expect(loginPlace({ ...place, login_country_code: null, login_country: 'Atlantis' }, 'uk')).toBe('Atlantis')
  })
})
