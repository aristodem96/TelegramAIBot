/** Country of an account (ADR-033): ISO codes come from the API, names are translated by the browser. */

/** The flag emoji of an ISO 3166 code ("UA" → 🇺🇦); empty for anything else. */
export function countryFlag(code: string | null | undefined): string {
  if (!code || !/^[A-Za-z]{2}$/.test(code)) return ''
  const base = 0x1f1e6 - 'A'.charCodeAt(0)
  return String.fromCodePoint(...code.toUpperCase().split('').map((c) => base + c.charCodeAt(0)))
}

/** The country name in the interface language; the code itself when the browser does not know it. */
export function countryName(code: string, language: string): string {
  try {
    return new Intl.DisplayNames([language], { type: 'region' }).of(code.toUpperCase()) ?? code
  } catch {
    return code
  }
}
