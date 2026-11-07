import { CircleAlert, TriangleAlert } from 'lucide-react'
import { useTranslation } from 'react-i18next'

import type { Issue } from './queries'
import { sortIssues } from './state'

/** Checker findings in the interface language by their stable code; the API's English text is only a fallback. */
export function IssueList({ issues }: { issues: Issue[] }) {
  const { t } = useTranslation()
  return (
    <ul className="flex flex-col gap-1">
      {sortIssues(issues).map((issue, i) => {
        const error = issue.level === 'error'
        const Icon = error ? CircleAlert : TriangleAlert
        return (
          <li key={`${issue.code}-${i}`} className={`flex items-start gap-1.5 text-xs ${error ? 'text-destructive' : 'text-amber-600 dark:text-amber-400'}`}>
            <Icon className="mt-0.5 size-3.5 shrink-0" aria-hidden />
            <span>{t(`issues.${issue.code}`, { ...issue.params, defaultValue: issue.message })}</span>
          </li>
        )
      })}
    </ul>
  )
}
