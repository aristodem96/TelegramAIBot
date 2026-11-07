import * as React from 'react'

import { cn } from '@/lib/utils'

const VARIANTS = {
  error: 'border-destructive/40 bg-destructive/10 text-destructive',
  info: 'border-amber-500/40 bg-amber-500/10 text-amber-800 dark:text-amber-200',
} as const

/** `error` (default) is announced at once; `info` is a notice that does not interrupt. */
function Alert({ className, variant = 'error', ...props }: React.ComponentProps<'div'> & { variant?: keyof typeof VARIANTS }) {
  return (
    <div
      role={variant === 'error' ? 'alert' : 'status'}
      className={cn('rounded-md border px-3 py-2 text-sm', VARIANTS[variant], className)}
      {...props}
    />
  )
}

export { Alert }
