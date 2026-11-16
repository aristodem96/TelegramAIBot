import { describe, expect, it } from 'vitest'

import { money as format } from './queries'

const money = (...args: Parameters<typeof format>) => format(...args).replace(/\s/g, ' ') // Intl puts a no-break space

describe('the Premium price', () => {
  it('reads the amount in the smallest unit of each currency', () => {
    expect(money(18999, 'TRY', 'en')).toBe('TRY 189.99')
    expect(money(2600, 'CLP', 'en')).toBe('CLP 2,600') // the Chilean peso has no cents
    expect(money(null, 'USD', 'en')).toBe('—')
  })
})
