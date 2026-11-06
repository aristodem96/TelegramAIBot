import { useTranslation } from 'react-i18next'

import { useAuth } from '@/auth/store'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'

export function DashboardPage() {
  const { t } = useTranslation()
  const { user } = useAuth()
  return (
    <Card>
      <CardHeader>
        <CardTitle>{t('dashboard.welcome', { email: user?.email })}</CardTitle>
        <CardDescription>{t('dashboard.intro')}</CardDescription>
      </CardHeader>
      <CardContent className="text-sm text-muted-foreground">{t('dashboard.ready')}</CardContent>
    </Card>
  )
}
