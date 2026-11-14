import { useQuery } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import { api, unwrap } from '@/api/client'
import type { components } from '@/api/schema'

export type JobRef = components['schemas']['JobRef']
export type JobState = components['schemas']['JobStateOut']['state']

/** How a batch of jobs ended: `failed` has what each failed job reported ("failed AuthKeyUnregisteredError", ...). */
export type JobOutcome = { total: number; failed: string[]; timedOut: boolean }

const POLL_MS = 1000
export const GIVE_UP_MS = 5 * 60 * 1000 // a job that takes longer than this is not followed any more (it still runs)
export const SLOW_JOBS_MS = 3 * 60 * 60 * 1000 // leaving many groups one by one, with pauses, takes a long time

const FINAL: JobState[] = ['done', 'failed', 'gone']

/** Follows background jobs started by a request: the panel asks the server how they go until they are all over, so
 *  nobody has to reload the page. `start(refs)` begins; `onSettled` runs once when everything is over (refresh the data). */
export function useJobs(onSettled?: (outcome: JobOutcome) => void, giveUpMs: number = GIVE_UP_MS) {
  const [refs, setRefs] = useState<JobRef[]>([])
  const [outcome, setOutcome] = useState<JobOutcome | null>(null)
  const settled = useRef(onSettled)
  settled.current = onSettled
  const ids = useMemo(() => refs.map((r) => r.job_id).filter(Boolean), [refs])
  const active = ids.length > 0 && outcome === null

  const query = useQuery({
    queryKey: ['jobs', ...ids],
    enabled: active,
    queryFn: async () => unwrap(await api.GET('/api/v1/jobs', { params: { query: { ids } } })),
    refetchInterval: POLL_MS,
    gcTime: 0,
    staleTime: 0,
  })

  const states = useMemo(() => new Map((query.data ?? []).map((s) => [s.job_id, s])), [query.data])
  const finished = ids.filter((id) => FINAL.includes(states.get(id)?.state ?? 'queued')).length

  useEffect(() => {
    if (!active || ids.length === 0 || finished < ids.length) return
    const failed = ids.flatMap((id) => (states.get(id)?.state === 'failed' ? [states.get(id)?.result ?? 'failed'] : []))
    const result = { total: ids.length, failed, timedOut: false }
    setOutcome(result)
    settled.current?.(result)
  }, [active, ids, finished, states])

  useEffect(() => {
    if (!active) return
    const id = setTimeout(() => {
      const result = { total: ids.length, failed: [], timedOut: true }
      setOutcome(result)
      settled.current?.(result)
    }, giveUpMs)
    return () => clearTimeout(id)
  }, [active, ids.length, giveUpMs])

  const start = useCallback((jobs: JobRef[]) => {
    const real = jobs.filter((j) => j.job_id)
    setOutcome(null)
    setRefs(real)
  }, [])
  const reset = useCallback(() => {
    setRefs([])
    setOutcome(null)
  }, [])

  /** What a job of this account (or chat, folder) is doing right now: for a spinner next to that very row. */
  const stateOf = useCallback(
    (id: number): JobState | null => {
      const ref = refs.find((r) => r.id === id)
      if (!ref || outcome !== null) return null
      return states.get(ref.job_id)?.state ?? 'queued'
    },
    [refs, states, outcome],
  )

  return { start, reset, running: active, finished, total: ids.length, outcome, stateOf }
}
