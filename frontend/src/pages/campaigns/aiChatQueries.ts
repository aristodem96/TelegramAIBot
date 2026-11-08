import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, unwrap } from '@/api/client'
import type { components } from '@/api/schema'
import i18n from '@/i18n'

export type AiChat = components['schemas']['AiChatOut']
export type AiChatItem = components['schemas']['AiChatItemOut']

const KEY = ['ai-chats'] as const

export function useAiChats() {
  return useQuery({ queryKey: [...KEY, 'list'], queryFn: async () => unwrap(await api.GET('/api/v1/ai/chats')) })
}

export function useAiChat(id: number | null) {
  return useQuery({
    queryKey: [...KEY, 'one', id],
    enabled: id !== null,
    queryFn: async () => unwrap(await api.GET('/api/v1/ai/chats/{chat_id}', { params: { path: { chat_id: id as number } } })),
  })
}

/** Sends a message: a new chat without `chatId`. The AI answers in the same request (it can take a while). */
export function useSendToAi(chatId: number | null) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (text: string) => {
      const body = { text, language: (['uk', 'en', 'ru'].includes(i18n.language) ? i18n.language : 'uk') as 'uk' | 'en' | 'ru' }
      return chatId === null
        ? unwrap(await api.POST('/api/v1/ai/chats', { body }))
        : unwrap(await api.POST('/api/v1/ai/chats/{chat_id}/messages', { params: { path: { chat_id: chatId } }, body }))
    },
    onSuccess: (chat) => {
      client.setQueryData([...KEY, 'one', chat.id], chat)
      void client.invalidateQueries({ queryKey: [...KEY, 'list'] })
      void client.invalidateQueries({ queryKey: ['campaigns'] })
    },
  })
}

export function useDeleteAiChat() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: async (id: number) => unwrap(await api.DELETE('/api/v1/ai/chats/{chat_id}', { params: { path: { chat_id: id } } })),
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  })
}
