import { useMutation } from '@tanstack/react-query'

import { api, unwrap } from '@/api/client'
import { updateUser } from '@/auth/store'

export function useSetTimezone() {
  return useMutation({
    mutationFn: async (timezone: string) => unwrap(await api.PATCH('/api/v1/me', { body: { timezone } })),
    onSuccess: (user) => updateUser(user),
  })
}
