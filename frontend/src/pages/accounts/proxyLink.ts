import type { ConnectionValue } from './ConnectionFields'

type Fill = Pick<ConnectionValue, 'proxyOn' | 'proxyType' | 'host' | 'port' | 'username' | 'password' | 'secret'>

/** What a proxy seller hands out, turned into the form's fields: a Telegram link (`tg://proxy?…`,
 *  `https://t.me/proxy?…`, `tg://socks?…`), a URL (`socks5://user:pass@host:port`, `http://…`), `user:pass@host:port`,
 *  `host:port@user:pass` or the plain `host:port:user:pass` / `host:port` line. null = not a proxy. */
export function parseProxy(text: string): Fill | null {
  const raw = text.trim()
  if (!raw) return null
  const link = /^(?:tg:\/\/|https?:\/\/t\.me\/)(proxy|socks)\?(.+)$/i.exec(raw)
  if (link) {
    const q = new URLSearchParams(link[2].replace(/&amp;/g, '&'))
    const host = q.get('server') ?? ''
    const port = q.get('port') ?? ''
    if (!host || !/^\d+$/.test(port)) return null
    if (link[1].toLowerCase() === 'proxy') {
      const secret = q.get('secret') ?? ''
      return secret ? { proxyOn: true, proxyType: 'mtproto', host, port, username: '', password: '', secret } : null
    }
    return { proxyOn: true, proxyType: 'socks5', host, port, username: q.get('user') ?? '', password: q.get('pass') ?? '', secret: '' }
  }
  // socks5://user:pass@host:port, socks5h://, socks://, http://, https:// (no path: that is a web page, not a proxy)
  const url = /^(socks5h?|socks|https?):\/\/(?:([^:@/\s]+)(?::([^@/\s]*))?@)?([^:@/\s]+):(\d{1,5})\/?$/i.exec(raw)
  if (url) {
    const [, scheme, user = '', pass = '', host, port] = url
    const type = scheme.toLowerCase().startsWith('http') ? 'http' : 'socks5'
    return { proxyOn: true, proxyType: type, host, port, username: decode(user), password: decode(pass), secret: '' }
  }
  const withAt = credentialsAt(raw)
  if (withAt) return withAt
  const parts = raw.split(':')
  if ((parts.length === 2 || parts.length === 4) && /^\d+$/.test(parts[1]) && parts[0] && !raw.includes('/')) {
    return { proxyOn: true, proxyType: 'socks5', host: parts[0], port: parts[1], username: parts[2] ?? '', password: parts[3] ?? '', secret: '' }
  }
  return null
}

function decode(value: string): string {
  try {
    return decodeURIComponent(value)
  } catch {
    return value
  }
}

const looksLikeHost = (value: string) => value.includes('.') || value === 'localhost'

/** `user:pass@host:port` or `host:port@user:pass` (both are common); the side that looks like a host wins. */
function credentialsAt(raw: string): Fill | null {
  const m = /^([^:@\s/]+):([^@\s/]*)@([^:@\s/]+):([^@\s/]*)$/.exec(raw)
  if (!m) return null
  const [, a, b, c, d] = m
  const userFirst = /^\d{1,5}$/.test(d) && looksLikeHost(c)
  const hostFirst = /^\d{1,5}$/.test(b) && looksLikeHost(a)
  if (userFirst && (!hostFirst || !looksLikeHost(a))) {
    return { proxyOn: true, proxyType: 'socks5', host: c, port: d, username: a, password: b, secret: '' }
  }
  if (hostFirst) return { proxyOn: true, proxyType: 'socks5', host: a, port: b, username: c, password: d, secret: '' }
  return null
}

