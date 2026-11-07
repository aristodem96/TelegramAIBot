import type { BatchItem, BatchStatus, ItemStatus } from './queries'

export const FIELDS = ['first_name', 'last_name', 'bio', 'username'] as const
export type Field = (typeof FIELDS)[number]

export type Templates = Record<Field, string>
export const EMPTY_TEMPLATES: Templates = { first_name: '', last_name: '', bio: '', username: '' }

/** Variables the service fills in itself; every other `{name}` is asked from the user. */
export const BUILT_IN = ['n', 'first_name', 'username'] as const

const VARIABLE = /\{(\w+)\}/g

/** Names of the user's own variables used in the templates, in order of appearance. */
export function customVariables(templates: Templates): string[] {
  const found: string[] = []
  for (const value of Object.values(templates)) {
    for (const match of value.matchAll(VARIABLE)) {
      const name = match[1]
      if (!(BUILT_IN as readonly string[]).includes(name) && !found.includes(name)) found.push(name)
    }
  }
  return found
}

/** The same substitution as the server (`profiles.render`): an unknown variable stays visible. */
export function renderTemplate(template: string, values: Record<string, string | number>): string {
  return template.replace(VARIABLE, (whole, name: string) => (name in values ? String(values[name]) : whole)).trim()
}

/** The first account's profile as the templates would make it: shown while typing. */
export function sample(templates: Templates, variables: Record<string, string>, account: { first_name?: string | null; username?: string | null }) {
  const values = { ...variables, n: 1, first_name: account.first_name ?? '', username: account.username ?? '' }
  return Object.fromEntries(FIELDS.map((f) => [f, templates[f] ? renderTemplate(templates[f], values) : ''])) as Templates
}

export function hasTemplates(templates: Templates): boolean {
  return FIELDS.some((f) => templates[f].trim() !== '')
}

export const batchStatusVariant: Record<BatchStatus, 'default' | 'success' | 'warning' | 'danger' | 'muted'> = {
  draft: 'muted',
  applying: 'warning',
  done: 'success',
  cancelled: 'muted',
}

export const itemStatusVariant: Record<ItemStatus, 'default' | 'success' | 'warning' | 'danger' | 'muted'> = {
  draft: 'muted',
  pending: 'warning',
  done: 'success',
  failed: 'danger',
  skipped: 'muted',
}

/** Share of accounts the worker is finished with, 0..100. */
export function progress(batch: { total: number; pending: number }): number {
  return batch.total === 0 ? 100 : Math.round(((batch.total - batch.pending) / batch.total) * 100)
}

/** Fields this item changes, for the result view ("avatar" included). */
export function changedFields(item: BatchItem): (Field | 'avatar')[] {
  const out: (Field | 'avatar')[] = FIELDS.filter((f) => item[f] !== null)
  if (item.avatar_media_id) out.push('avatar')
  return out
}
