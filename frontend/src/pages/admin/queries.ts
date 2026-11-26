import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, unwrap } from '@/api/client'
import type { components } from '@/api/schema'

export type AuditEntry = components['schemas']['AuditOut']

export type AuditActor = components['schemas']['AuditActor']

/** Who made an entry: e-mail, else the Telegram @username (users registered through Telegram have no e-mail), else
 * the id; an entry without an actor was made by the service itself. */
export function actorLabel(
  e: { actor_id: number | null; actor_email: string | null; actor_username?: string | null },
  system: string,
): string {
  if (e.actor_email) return e.actor_email
  if (e.actor_username) return `@${e.actor_username}`
  return e.actor_id ? `#${e.actor_id}` : system
}

/** The same for a row of the user filter. */
export function userLabel(u: { id: number; email: string | null; username: string | null }): string {
  return u.email ?? (u.username ? `@${u.username}` : `#${u.id}`)
}

export type AuditFilters = {
  q?: string
  actorId?: number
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
              actor_id: filters.actorId,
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

export function useAuditActors() {
  return useQuery({
    queryKey: ['admin', 'audit-actors'],
    queryFn: async () => unwrap(await api.GET('/api/v1/admin/audit/actors')),
  })
}

export function useAuditActions() {
  return useQuery({
    queryKey: ['admin', 'audit-actions'],
    queryFn: async () => unwrap(await api.GET('/api/v1/admin/audit/actions')),
  })
}

// ---- users (7.2) ----

export type AdminUserRow = components['schemas']['AdminUserRow']
export type AdminUser = components['schemas']['AdminUserDetail']
export type LimitKind = components['schemas']['LimitKind']
export type Restriction = components['schemas']['Restriction']
export type UserRole = components['schemas']['UserRole']

// Every kind the API knows (a test compares it with openapi.json): the user card builds one field per kind.
export const LIMIT_KINDS: LimitKind[] = [
  'accounts',
  'chats_per_account',
  'publications_per_day',
  'ai_generations',
  'active_campaigns',
  'searches_per_day',
  'direct_per_day',
]
export const RESTRICTIONS: Restriction[] = ['ai', 'new_accounts', 'new_campaigns']
export const USERS_PAGE = 50

export type UserFilters = {
  q?: string
  role?: string
  status?: string
  plan?: string
  planState?: string
  activeDays?: number
}

export function useAdminUsers(filters: UserFilters, page: number) {
  return useQuery({
    queryKey: ['admin', 'users', filters, page],
    placeholderData: keepPreviousData,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/admin/users', {
          params: {
            query: {
              q: filters.q || undefined,
              role: (filters.role || undefined) as UserRole | undefined,
              status: (filters.status || undefined) as 'active' | 'blocked' | undefined,
              plan: filters.plan || undefined,
              plan_state: (filters.planState || undefined) as 'trial' | 'active' | 'grace' | 'expired' | undefined,
              active_days: filters.activeDays,
              limit: USERS_PAGE,
              offset: page * USERS_PAGE,
            },
          },
        }),
      ),
  })
}

export function useAdminUser(id: number) {
  return useQuery({
    queryKey: ['admin', 'user', id],
    queryFn: async () => unwrap(await api.GET('/api/v1/admin/users/{user_id}', { params: { path: { user_id: id } } })),
  })
}

/** Every action returns the fresh card; the cache of that card and the list are refreshed. */
function useUserAction<V>(id: number, call: (vars: V) => Promise<AdminUser>) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: call,
    onSuccess: (card) => {
      client.setQueryData(['admin', 'user', id], card)
      void client.invalidateQueries({ queryKey: ['admin', 'users'] })
      void client.invalidateQueries({ queryKey: ['admin', 'audit'] })
    },
  })
}

const path = (id: number) => ({ params: { path: { user_id: id } } })

export function useUserActions(id: number) {
  const client = useQueryClient()
  return {
    block: useUserAction(id, async (reason: string) => unwrap(await api.POST('/api/v1/admin/users/{user_id}/block', { ...path(id), body: { reason } }))),
    unblock: useUserAction(id, async (_: void) => unwrap(await api.POST('/api/v1/admin/users/{user_id}/unblock', path(id)))),
    restrictions: useUserAction(id, async (body: components['schemas']['RestrictionsIn']) =>
      unwrap(await api.PUT('/api/v1/admin/users/{user_id}/restrictions', { ...path(id), body })),
    ),
    grant: useUserAction(id, async (body: components['schemas']['GrantIn']) =>
      unwrap(await api.POST('/api/v1/admin/users/{user_id}/subscription', { ...path(id), body })),
    ),
    role: useUserAction(id, async (role: UserRole) => unwrap(await api.PUT('/api/v1/admin/users/{user_id}/role', { ...path(id), body: { role } }))),
    note: useUserAction(id, async (note: string | null) => unwrap(await api.PUT('/api/v1/admin/users/{user_id}/note', { ...path(id), body: { note } }))),
    stopCampaigns: useMutation({
      mutationFn: async () => unwrap(await api.POST('/api/v1/admin/users/{user_id}/stop-campaigns', path(id))),
      onSuccess: () => void client.invalidateQueries({ queryKey: ['admin'] }),
    }),
    resetPassword: useMutation({
      mutationFn: async () => unwrap(await api.POST('/api/v1/admin/users/{user_id}/reset-password', path(id))),
      onSuccess: () => void client.invalidateQueries({ queryKey: ['admin'] }),
    }),
    logout: useMutation({
      mutationFn: async () => unwrap(await api.POST('/api/v1/admin/users/{user_id}/logout', path(id))),
      onSuccess: () => void client.invalidateQueries({ queryKey: ['admin'] }),
    }),
  }
}

// ---- service settings and plans (7.3) ----

export type Settings = components['schemas']['SettingsOut']
export type LocalizedText = components['schemas']['LocalizedText']
export type AdminPlan = components['schemas']['AdminPlanOut']
export type PlanUpdate = components['schemas']['PlanUpdate']
export type ServiceStatus = components['schemas']['ServiceStatusOut']

export function useServiceSettings() {
  return useQuery({
    queryKey: ['admin', 'settings'],
    queryFn: async () => unwrap(await api.GET('/api/v1/admin/settings')),
  })
}

export function useAdminPlans() {
  return useQuery({
    queryKey: ['admin', 'plans'],
    queryFn: async () => unwrap(await api.GET('/api/v1/admin/plans')),
  })
}

function useSettingsMutation<V>(call: (vars: V) => Promise<Settings>) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: call,
    onSuccess: (settings) => {
      client.setQueryData(['admin', 'settings'], settings)
      void client.invalidateQueries({ queryKey: ['service-status'] })
      void client.invalidateQueries({ queryKey: ['admin', 'audit'] })
    },
  })
}

export const useSetAnnouncement = () =>
  useSettingsMutation(async (body: components['schemas']['AnnouncementIn']) =>
    unwrap(await api.PUT('/api/v1/admin/settings/announcement', { body })),
  )

export const useSetAccountLimits = () =>
  useSettingsMutation(async (body: components['schemas']['AccountLimits']) =>
    unwrap(await api.PUT('/api/v1/admin/settings/limits', { body })),
  )

export const useSetMaintenance = () =>
  useSettingsMutation(async (body: components['schemas']['MaintenanceIn']) =>
    unwrap(await api.PUT('/api/v1/admin/settings/maintenance', { body })),
  )

export function useUpdatePlan() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (vars: { code: string; body: PlanUpdate }) =>
      unwrap(await api.PUT('/api/v1/admin/plans/{code}', { params: { path: { code: vars.code } }, body: vars.body })),
    onSuccess: (plans) => {
      client.setQueryData(['admin', 'plans'], plans)
      void client.invalidateQueries({ queryKey: ['billing'] })
      void client.invalidateQueries({ queryKey: ['admin', 'audit'] })
    },
  })
}

/** The notices at the top of every user's panel. */
export function useServiceStatus() {
  return useQuery({
    queryKey: ['service-status'],
    queryFn: async () => unwrap(await api.GET('/api/v1/service/status')),
    refetchInterval: 60_000,
    retry: false,
  })
}

/** The text in the interface language, or the first filled one. */
export function pickText(text: LocalizedText | undefined, language: string): string {
  if (!text) return ''
  const own = (text as Record<string, string>)[language.slice(0, 2)]
  return own?.trim() || text.uk.trim() || text.en.trim() || text.ru.trim()
}

// ---- stop words (7.4) ----

export type StopWord = components['schemas']['StopWordOut']
export type StopWordKind = components['schemas']['StopWordKind']

export function useStopWords() {
  return useQuery({
    queryKey: ['admin', 'stop-words'],
    queryFn: async () => unwrap(await api.GET('/api/v1/admin/stop-words')),
  })
}

export function useAddStopWord() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (body: components['schemas']['StopWordIn']) => unwrap(await api.POST('/api/v1/admin/stop-words', { body })),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['admin', 'stop-words'] })
      void client.invalidateQueries({ queryKey: ['admin', 'audit'] })
    },
  })
}

export function useRemoveStopWord() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (id: number) => unwrap(await api.DELETE('/api/v1/admin/stop-words/{word_id}', { params: { path: { word_id: id } } })),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['admin', 'stop-words'] })
      void client.invalidateQueries({ queryKey: ['admin', 'audit'] })
    },
  })
}

export function useTestStopWords() {
  return useMutation({
    mutationFn: async (html: string) => unwrap(await api.POST('/api/v1/admin/stop-words/test', { body: { html } })),
  })
}

// ---- moderation: accounts and content (7.4b) ----

export type SessionExport = components['schemas']['SessionExportOut']
export type AdminAccountRow = components['schemas']['AdminAccountRow']
export type AdminAccount = components['schemas']['AdminAccountDetail']
export type AdminPostRow = components['schemas']['AdminPostRow']
export type AdminPost = components['schemas']['AdminPostDetail']
export type AdminCampaignRow = components['schemas']['AdminCampaignRow']
export type AdminCampaign = components['schemas']['AdminCampaignDetail']
export type AdminPublicationRow = components['schemas']['AdminPublicationRow']

export const MODERATION_PAGE = 50

export type AccountFilters = { q?: string; owner?: string; status?: string; premium?: string; spam?: string; country?: string }

/** Accounts of every user per phone country (for the filter and the distribution). */
export function useAdminAccountCountries() {
  return useQuery({
    queryKey: ['admin', 'accounts', 'countries'],
    queryFn: async () => unwrap(await api.GET('/api/v1/admin/accounts/countries')),
    staleTime: 60_000,
  })
}

export function useAdminAccounts(filters: AccountFilters, page: number) {
  return useQuery({
    queryKey: ['admin', 'accounts', filters, page],
    placeholderData: keepPreviousData,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/admin/accounts', {
          params: {
            query: {
              q: filters.q || undefined,
              owner: filters.owner || undefined,
              status: (filters.status || undefined) as AdminAccountRow['status'] | undefined,
              premium: filters.premium ? filters.premium === 'yes' : undefined,
              spam: (filters.spam || undefined) as 'free' | 'limited' | 'blocked' | 'unknown' | undefined,
              country: filters.country || undefined,
              limit: MODERATION_PAGE,
              offset: page * MODERATION_PAGE,
            },
          },
        }),
      ),
  })
}

export function useAdminAccount(id: number) {
  return useQuery({
    queryKey: ['admin', 'account', id],
    queryFn: async () => unwrap(await api.GET('/api/v1/admin/accounts/{account_id}', { params: { path: { account_id: id } } })),
  })
}

export function useAccountActions(id: number) {
  const client = useQueryClient()
  const path = { params: { path: { account_id: id } } }
  const done = (card: AdminAccount) => {
    client.setQueryData(['admin', 'account', id], card)
    void client.invalidateQueries({ queryKey: ['admin', 'accounts'] })
    void client.invalidateQueries({ queryKey: ['admin', 'audit'] })
  }
  return {
    pause: useMutation({
      mutationFn: async (body: components['schemas']['PauseIn']) => unwrap(await api.POST('/api/v1/admin/accounts/{account_id}/pause', { ...path, body })),
      onSuccess: done,
    }),
    resume: useMutation({
      mutationFn: async (_: void) => unwrap(await api.POST('/api/v1/admin/accounts/{account_id}/resume', path)),
      onSuccess: done,
    }),
    deactivate: useMutation({
      mutationFn: async (reason: string) => unwrap(await api.POST('/api/v1/admin/accounts/{account_id}/deactivate', { ...path, body: { reason } })),
      onSuccess: done,
    }),
    reactivate: useMutation({
      mutationFn: async (_: void) => unwrap(await api.POST('/api/v1/admin/accounts/{account_id}/reactivate', path)),
      onSuccess: done,
    }),
    excludeChat: useMutation({
      mutationFn: async (body: components['schemas']['ExcludeChatIn']) =>
        unwrap(await api.POST('/api/v1/admin/accounts/{account_id}/exclude-chat', { ...path, body })),
      onSuccess: done,
    }),
    includeChat: useMutation({
      mutationFn: async (chatId: number) =>
        unwrap(await api.POST('/api/v1/admin/accounts/{account_id}/include-chat/{chat_id}', { params: { path: { account_id: id, chat_id: chatId } } })),
      onSuccess: done,
    }),
    exportSession: useMutation({
      mutationFn: async (body: components['schemas']['SessionExportIn']) =>
        unwrap(await api.POST('/api/v1/admin/accounts/{account_id}/export-session', { ...path, body })),
      onSuccess: () => void client.invalidateQueries({ queryKey: ['admin', 'audit'] }),
      gcTime: 0, // the secret is not kept in the cache
    }),
    disconnect: useMutation({
      mutationFn: async (reason: string) => unwrap(await api.POST('/api/v1/admin/accounts/{account_id}/disconnect', { ...path, body: { reason } })),
      onSuccess: () => {
        void client.invalidateQueries({ queryKey: ['admin'] })
      },
    }),
  }
}

export type PostFilters = { q?: string; owner?: string; source?: string; blocked?: string }

export function useAdminPosts(filters: PostFilters, page: number) {
  return useQuery({
    queryKey: ['admin', 'posts', filters, page],
    placeholderData: keepPreviousData,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/admin/content/posts', {
          params: {
            query: {
              q: filters.q || undefined,
              owner: filters.owner || undefined,
              source: (filters.source || undefined) as 'editor' | 'import' | 'ai' | undefined,
              blocked: filters.blocked ? filters.blocked === 'yes' : undefined,
              limit: MODERATION_PAGE,
              offset: page * MODERATION_PAGE,
            },
          },
        }),
      ),
  })
}

export function useAdminPost(id: number | null) {
  return useQuery({
    queryKey: ['admin', 'post', id],
    enabled: id != null,
    queryFn: async () => unwrap(await api.GET('/api/v1/admin/content/posts/{post_id}', { params: { path: { post_id: id as number } } })),
  })
}

export function usePostActions(id: number) {
  const client = useQueryClient()
  const path = { params: { path: { post_id: id } } }
  const done = (card: AdminPost) => {
    client.setQueryData(['admin', 'post', id], card)
    void client.invalidateQueries({ queryKey: ['admin', 'posts'] })
    void client.invalidateQueries({ queryKey: ['admin', 'audit'] })
  }
  return {
    block: useMutation({
      mutationFn: async (reason: string) => unwrap(await api.POST('/api/v1/admin/content/posts/{post_id}/block', { ...path, body: { reason } })),
      onSuccess: done,
    }),
    unblock: useMutation({
      mutationFn: async (_: void) => unwrap(await api.POST('/api/v1/admin/content/posts/{post_id}/unblock', path)),
      onSuccess: done,
    }),
  }
}

export type CampaignFilters = { q?: string; owner?: string; status?: string; ai?: string }

export function useAdminCampaigns(filters: CampaignFilters, page: number) {
  return useQuery({
    queryKey: ['admin', 'campaigns', filters, page],
    placeholderData: keepPreviousData,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/admin/content/campaigns', {
          params: {
            query: {
              q: filters.q || undefined,
              owner: filters.owner || undefined,
              status: (filters.status || undefined) as AdminCampaignRow['status'] | undefined,
              ai: filters.ai ? filters.ai === 'yes' : undefined,
              limit: MODERATION_PAGE,
              offset: page * MODERATION_PAGE,
            },
          },
        }),
      ),
  })
}

export function useAdminCampaign(id: number | null) {
  return useQuery({
    queryKey: ['admin', 'campaign', id],
    enabled: id != null,
    queryFn: async () =>
      unwrap(await api.GET('/api/v1/admin/content/campaigns/{campaign_id}', { params: { path: { campaign_id: id as number } } })),
  })
}

export function useStopCampaign(id: number) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (reason: string) =>
      unwrap(await api.POST('/api/v1/admin/content/campaigns/{campaign_id}/stop', { params: { path: { campaign_id: id } }, body: { reason } })),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['admin'] })
    },
  })
}

export type PublicationFilters = { q?: string; owner?: string; status?: string; errorCode?: string; accountId?: number; campaignId?: number }

export function useAdminPublications(filters: PublicationFilters, page: number) {
  return useQuery({
    queryKey: ['admin', 'publications', filters, page],
    placeholderData: keepPreviousData,
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/admin/content/publications', {
          params: {
            query: {
              q: filters.q || undefined,
              owner: filters.owner || undefined,
              status: (filters.status || undefined) as AdminPublicationRow['status'] | undefined,
              error_code: filters.errorCode || undefined,
              account_id: filters.accountId,
              campaign_id: filters.campaignId,
              limit: MODERATION_PAGE,
              offset: page * MODERATION_PAGE,
            },
          },
        }),
      ),
  })
}

// ---- global statistics (7.6) ----

export type UsersStats = components['schemas']['UsersStats']
export type FinanceStats = components['schemas']['FinanceStats']
export type TelegramStats = components['schemas']['TelegramStats']
export type ErrorsStats = components['schemas']['ErrorsStats']
export type AiStats = components['schemas']['AiStats']
export type SystemStats = components['schemas']['SystemStats']
export type QueueJob = components['schemas']['QueueJob']

const stats = (name: 'users' | 'finance' | 'telegram' | 'errors' | 'ai') => name

export const useUsersStats = (days: number) =>
  useQuery({
    queryKey: ['admin', 'stats', stats('users'), days],
    placeholderData: keepPreviousData,
    queryFn: async () => unwrap(await api.GET('/api/v1/admin/stats/users', { params: { query: { days } } })),
  })
export const useFinanceStats = (days: number) =>
  useQuery({
    queryKey: ['admin', 'stats', stats('finance'), days],
    placeholderData: keepPreviousData,
    queryFn: async () => unwrap(await api.GET('/api/v1/admin/stats/finance', { params: { query: { days } } })),
  })
export const useTelegramStats = (days: number) =>
  useQuery({
    queryKey: ['admin', 'stats', stats('telegram'), days],
    placeholderData: keepPreviousData,
    queryFn: async () => unwrap(await api.GET('/api/v1/admin/stats/telegram', { params: { query: { days } } })),
  })
export const useErrorsStats = (days: number) =>
  useQuery({
    queryKey: ['admin', 'stats', stats('errors'), days],
    placeholderData: keepPreviousData,
    queryFn: async () => unwrap(await api.GET('/api/v1/admin/stats/errors', { params: { query: { days } } })),
  })
export const useAiStats = (days: number) =>
  useQuery({
    queryKey: ['admin', 'stats', stats('ai'), days],
    placeholderData: keepPreviousData,
    queryFn: async () => unwrap(await api.GET('/api/v1/admin/stats/ai', { params: { query: { days } } })),
  })
export const useSystemStats = () =>
  useQuery({
    queryKey: ['admin', 'stats', 'system'],
    refetchInterval: 30000,
    queryFn: async () => unwrap(await api.GET('/api/v1/admin/stats/system')),
  })

/** What is behind the "Queue" and "Connected accounts" tiles: loaded while the dialog is open, refreshed every 10 s. */
export const useQueueJobs = (enabled: boolean) =>
  useQuery({
    queryKey: ['admin', 'stats', 'system', 'queue'],
    enabled,
    refetchInterval: 10000,
    queryFn: async () => unwrap(await api.GET('/api/v1/admin/stats/system/queue')),
  })
export const useConnectedAccounts = (enabled: boolean) =>
  useQuery({
    queryKey: ['admin', 'stats', 'system', 'clients'],
    enabled,
    refetchInterval: 10000,
    queryFn: async () => unwrap(await api.GET('/api/v1/admin/stats/system/clients')),
  })

// ---- tracked links of the owner's advertising (ADR-046) ----

export type TrackedLink = components['schemas']['LinkOut']
export type LinkDetail = components['schemas']['LinkDetailOut']
const LINKS = ['admin', 'links'] as const

export function useLinks() {
  return useQuery({ queryKey: LINKS, queryFn: async () => unwrap(await api.GET('/api/v1/admin/links')) })
}

export function useLink(id: number) {
  return useQuery({
    queryKey: [...LINKS, id],
    queryFn: async () => unwrap(await api.GET('/api/v1/admin/links/{link_id}', { params: { path: { link_id: id } } })),
    refetchInterval: 30_000,
  })
}

export function useCreateLink() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (body: components['schemas']['LinkCreate']) => unwrap(await api.POST('/api/v1/admin/links', { body })),
    onSuccess: () => client.invalidateQueries({ queryKey: LINKS }),
  })
}

export function useUpdateLink(id: number) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (body: components['schemas']['LinkUpdate']) =>
      unwrap(await api.PATCH('/api/v1/admin/links/{link_id}', { params: { path: { link_id: id } }, body })),
    onSuccess: () => client.invalidateQueries({ queryKey: LINKS }),
  })
}

export function useDeleteLink() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (id: number) => unwrap(await api.DELETE('/api/v1/admin/links/{link_id}', { params: { path: { link_id: id } } })),
    onSuccess: () => client.invalidateQueries({ queryKey: LINKS }),
  })
}

// ---- the server: how loaded it is and when to expand it (owner, ADR-047) ----

export type ServerStatus = components['schemas']['ServerOut']

export function useServer(days: number) {
  return useQuery({
    queryKey: ['admin', 'server', days],
    queryFn: async () => unwrap(await api.GET('/api/v1/admin/server', { params: { query: { days } } })),
    refetchInterval: 30_000,
    placeholderData: keepPreviousData,
  })
}

// ---- the health model (ADR-063, owner only) ----

export type HealthAdmin = components['schemas']['HealthAdminOut']

export function useHealthModel() {
  return useQuery({
    queryKey: ['admin', 'health'],
    queryFn: async () => unwrap(await api.GET('/api/v1/admin/health')),
    refetchInterval: 60_000,
  })
}

export function useTrainHealth() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async () => unwrap(await api.POST('/api/v1/admin/health/train')),
    onSuccess: (data) => client.setQueryData(['admin', 'health'], data),
  })
}

/** The line before a block over every account of the service (ADR-064), worked out with the health snapshots. */
export function useServiceLimits() {
  return useQuery({
    queryKey: ['admin', 'health', 'limits'],
    queryFn: async () => unwrap(await api.GET('/api/v1/admin/health/limits')),
    refetchInterval: 5 * 60_000,
  })
}
