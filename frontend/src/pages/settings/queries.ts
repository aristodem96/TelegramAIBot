import { useMutation } from '@tanstack/react-query'

import { api, unwrap } from '@/api/client'
import { updateUser } from '@/auth/store'

export function useSetTimezone() {
  return useMutation({
    mutationFn: async (timezone: string) => unwrap(await api.PATCH('/api/v1/me', { body: { timezone } })),
    onSuccess: (user) => updateUser(user),
  })
}

export function useLinkTelegram() {
  return useMutation({
    mutationFn: async (auth: Record<string, string | number>) =>
      unwrap(await api.POST('/api/v1/auth/telegram/link', { body: { auth, accept_terms: false } })),
    onSuccess: (user) => updateUser(user),
  })
}

export function useUnlinkTelegram() {
  return useMutation({
    mutationFn: async () => unwrap(await api.DELETE('/api/v1/auth/telegram/link')),
    onSuccess: (user) => updateUser(user),
  })
}

export function useLinkGoogle() {
  return useMutation({
    mutationFn: async (credential: string) =>
      unwrap(await api.POST('/api/v1/auth/google/link', { body: { credential, accept_terms: false } })),
    onSuccess: (user) => updateUser(user),
  })
}

export function useUnlinkGoogle() {
  return useMutation({
    mutationFn: async () => unwrap(await api.DELETE('/api/v1/auth/google/link')),
    onSuccess: (user) => updateUser(user),
  })
}
