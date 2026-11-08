import { keepPreviousData, useQuery } from '@tanstack/react-query'

import { api, unwrap } from '@/api/client'
import type { components } from '@/api/schema'

export type AuditEntry = components['schemas']['AuditOut']

export type AuditFilters = {
  q?: string
  action?: string
  adminOnly?: boolean
  dateFrom?: string // ISO instant
  dateTo?: string
}

export const AUDIT_PAGE = 50

export function useAudit(filters: AuditFilters, page: number) {
  return useQuery({
    queryKey: ['admin', 'audit', filters, page],
    placeholderData: keepPreviousData,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/admin/audit', {
          params: {
            query: {
              q: filters.q || undefined,
              action: filters.action || undefined,
              admin_only: filters.adminOnly || undefined,
              date_from: filters.dateFrom,
              date_to: filters.dateTo,
              limit: AUDIT_PAGE,
              offset: page * AUDIT_PAGE,
            },
          },
        }),
      ),
  })
}

export function useAuditActions() {
  return useQuery({
    queryKey: ['admin', 'audit-actions'],
    queryFn: async () => unwrap(await api.GET('/api/v1/admin/audit/actions')),
  })
}
