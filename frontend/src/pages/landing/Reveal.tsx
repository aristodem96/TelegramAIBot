import type { CSSProperties, ReactNode } from 'react'

import { cn } from '@/lib/utils'
import { useReveal } from './useReveal'

/** A block that fades in when it scrolls into view; `delay` (ms) staggers neighbours. */
export function Reveal({ children, delay = 0, className }: { children: ReactNode; delay?: number; className?: string }) {
  const ref = useReveal<HTMLDivElement>()
  return (
    <div ref={ref} className={cn('lp-reveal', className)} style={{ '--lp-delay': `${delay}ms` } as CSSProperties}>
      {children}
    </div>
  )
}
