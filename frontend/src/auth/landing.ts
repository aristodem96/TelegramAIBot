/** Where a user goes right after logging in: the page they were sent away from, if they may open it, else home.
 * Another account may log in on the same screen (an owner leaves, an ordinary user comes), so a remembered admin page
 * is only kept for admins and owners. */
export function landingPath(from: string | undefined, role: string | undefined): string {
  if (!from || from === '/login' || from === '/register') return '/'
  if (from.startsWith('/admin') && role !== 'admin' && role !== 'owner') return '/'
  return from
}
