import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import { Checkbox } from '@/components/ui/checkbox'
import { Label } from '@/components/ui/label'
import { cn } from '@/lib/utils'

export function Field({ label, htmlFor, hint, children, className }: { label: string; htmlFor?: string; hint?: string; children: ReactNode; className?: string }) {
  return (
    <div className={cn('flex flex-col gap-2', className)}>
      <Label htmlFor={htmlFor}>{label}</Label>
      {children}
      {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
    </div>
  )
}

/** A checkbox with a label and an optional explanation underneath. */
export function Check({ checked, onChange, label, hint, disabled }: { checked: boolean; onChange: (v: boolean) => void; label: string; hint?: string; disabled?: boolean }) {
  return (
    <label className={cn('flex items-start gap-2 text-sm', disabled && 'opacity-50')}>
      <Checkbox className="mt-0.5" checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
      <span>
        {label}
        {hint && <span className="block text-xs text-muted-foreground">{hint}</span>}
      </span>
    </label>
  )
}

export type Choice<T extends string> = { value: T; label: string; hint?: string }

/** A few exclusive options with a short explanation each. */
export function Choices<T extends string>({ name, value, onChange, options }: { name: string; value: T; onChange: (v: T) => void; options: Choice<T>[] }) {
  return (
    <div role="radiogroup" aria-label={name} className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
      {options.map((o) => (
        <label
          key={o.value}
          className={cn(
            'flex cursor-pointer flex-col gap-1 rounded-lg border p-3 text-sm has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring',
            value === o.value ? 'border-primary bg-primary/5' : 'hover:bg-accent/40',
          )}
        >
          <span className="flex items-center gap-2 font-medium">
            <input type="radio" name={name} className="accent-primary" checked={value === o.value} onChange={() => onChange(o.value)} />
            {o.label}
          </span>
          {o.hint && <span className="text-xs text-muted-foreground">{o.hint}</span>}
        </label>
      ))}
    </div>
  )
}

/** What is wrong in a step, in the interface language (`<prefix>.<CODE>`). */
export function Problems({ codes, prefix }: { codes: string[]; prefix: string }) {
  const { t } = useTranslation()
  if (codes.length === 0) return null
  return (
    <ul className="flex flex-col gap-1 text-xs text-destructive">
      {codes.map((c) => (
        <li key={c}>{t(`${prefix}.${c}`)}</li>
      ))}
    </ul>
  )
}
