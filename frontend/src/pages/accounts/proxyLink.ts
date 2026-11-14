import type { ConnectionValue } from './ConnectionFields'

type Fill = Pick<ConnectionValue, 'proxyOn' | 'proxyType' | 'host' | 'port' | 'username' | 'password' | 'secret'>

/** What a proxy seller hands out, turned into the form's fields: a Telegram link (`tg://proxy?…`,
 *  `https://t.me/proxy?…`, `tg://socks?…`) or the plain `host:port:user:pass` / `host:port` line. null = not a proxy. */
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
  const parts = raw.split(':')
  if ((parts.length === 2 || parts.length === 4) && /^\d+$/.test(parts[1]) && parts[0] && !raw.includes('/')) {
    return { proxyOn: true, proxyType: 'socks5', host: parts[0], port: parts[1], username: parts[2] ?? '', password: parts[3] ?? '', secret: '' }
  }
  return null
}
