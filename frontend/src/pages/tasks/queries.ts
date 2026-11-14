import { useQuery } from '@tanstack/react-query'

import { api, unwrap } from '@/api/client'
import type { components } from '@/api/schema'

export type ActiveTask = components['schemas']['ActiveTaskOut']

const FAST_MS = 5_000 // something is running: the block follows it closely
const IDLE_MS = 20_000

/** What the user has running now; refreshes quickly while there is something to follow. */
export function useActiveTasks() {
  return useQuery({
    queryKey: ['tasks', 'active'],
    queryFn: async () => unwrap(await api.GET('/api/v1/tasks/active')),
    refetchInterval: (q) => ((q.state.data?.length ?? 0) > 0 ? FAST_MS : IDLE_MS),
  })
}
