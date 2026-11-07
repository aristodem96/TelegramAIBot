import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, unwrap } from '@/api/client'
import type { components } from '@/api/schema'

type Schemas = components['schemas']
export type Template = Schemas['TemplateOut']
export type TemplateInput = Schemas['TemplateIn']
export type Generation = Schemas['GenerationOut']
export type Variant = Schemas['VariantOut']
export type EditAction = Schemas['EditIn']['action']

const KEY = ['ai'] as const

export function useGenerate() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (body: Schemas['GenerateIn']) => unwrap(await api.POST('/api/v1/ai/generate', { body })),
    onSuccess: () => client.invalidateQueries({ queryKey: [...KEY, 'usage'] }),
  })
}

export function useEditWithAi() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (body: Schemas['EditIn']) => unwrap(await api.POST('/api/v1/ai/edit', { body })),
    onSuccess: () => client.invalidateQueries({ queryKey: [...KEY, 'usage'] }),
  })
}

export function useTemplates() {
  return useQuery({
    queryKey: [...KEY, 'templates'],
    queryFn: async () => unwrap(await api.GET('/api/v1/ai/templates')),
  })
}

export function useSaveTemplate(id: number | null) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (body: Schemas['TemplateIn']) =>
      id === null
        ? unwrap(await api.POST('/api/v1/ai/templates', { body }))
        : unwrap(await api.PATCH('/api/v1/ai/templates/{template_id}', { params: { path: { template_id: id } }, body })),
    onSuccess: () => client.invalidateQueries({ queryKey: [...KEY, 'templates'] }),
  })
}

export function useDeleteTemplate() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (id: number) =>
      unwrap(await api.DELETE('/api/v1/ai/templates/{template_id}', { params: { path: { template_id: id } } })),
    onSuccess: () => client.invalidateQueries({ queryKey: [...KEY, 'templates'] }),
  })
}

export function useUsage(days: number) {
  return useQuery({
    queryKey: [...KEY, 'usage', days],
    queryFn: async () => unwrap(await api.GET('/api/v1/ai/usage', { params: { query: { days } } })),
  })
}

/** Saves a variant the user liked as a post of its own (marked as written by the AI). */
export function useSaveVariant() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (input: { html: string; title: string; mediaIds: number[]; premium: boolean }) =>
      unwrap(
        await api.POST('/api/v1/posts', {
          body: {
            html: input.html,
            title: input.title,
            media_ids: input.mediaIds,
            premium_fallback: input.premium,
            source: 'ai',
          },
        }),
      ),
    onSuccess: () => client.invalidateQueries({ queryKey: ['posts'] }),
  })
}
