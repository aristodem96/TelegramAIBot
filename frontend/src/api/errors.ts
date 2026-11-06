import type { TFunction } from 'i18next'

import type { components } from './schema'

export type ErrorBody = components['schemas']['ErrorResponse']

/** An error answered by the API (`{code, message, params}`) or a failed request (`status` 0, code NETWORK_ERROR). */
export class ApiError extends Error {
  constructor(
    public readonly status: number,
    public readonly code: string,
    message: string,
    public readonly params: Record<string, unknown> = {},
  ) {
    super(message)
    this.name = 'ApiError'
  }
}

export function isErrorBody(value: unknown): value is ErrorBody {
  return typeof value === 'object' && value !== null && typeof (value as ErrorBody).code === 'string'
}

export function toApiError(status: number, body: unknown): ApiError {
  if (isErrorBody(body)) return new ApiError(status, body.code, body.message ?? body.code, body.params ?? {})
  return new ApiError(status, 'UNKNOWN', `HTTP ${status}`)
}

/** Text for the user: by the stable code, in the interface language; unknown codes fall back to a generic text. */
export function errorMessage(t: TFunction, error: unknown): string {
  if (error instanceof ApiError) {
    return t(`errors.${error.code}`, { ...error.params, message: error.message, defaultValue: t('errors.UNKNOWN') })
  }
  return t('errors.UNKNOWN')
}
