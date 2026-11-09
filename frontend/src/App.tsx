import { Navigate, Outlet, Route, Routes, useLocation } from 'react-router-dom'
import { useTranslation } from 'react-i18next'

import { landingPath } from '@/auth/landing'
import { useAuth } from '@/auth/store'
import { AppShell } from '@/components/AppShell'
import { AdminLayout, OwnerOnly } from '@/pages/admin/AdminLayout'
import { AuditPage } from '@/pages/admin/AuditPage'
import { OverviewPage } from '@/pages/admin/OverviewPage'
import { OwnerTaskForm } from '@/pages/admin/OwnerTaskForm'
import { OwnerTaskPage } from '@/pages/admin/OwnerTaskPage'
import { OwnerTasksPage } from '@/pages/admin/OwnerTasksPage'
import { CatalogAdminPage } from '@/pages/admin/CatalogAdminPage'
import { CatalogPage } from '@/pages/catalog/CatalogPage'
import { ModerationLayout } from '@/pages/admin/ModerationLayout'
import { SettingsPage as AdminSettingsPage } from '@/pages/admin/SettingsPage'
import { AdminAccountPage } from '@/pages/admin/AdminAccountPage'
import { AccountsPage as AdminAccountsPage } from '@/pages/admin/AccountsPage'
import { CampaignsPage as AdminCampaignsPage } from '@/pages/admin/CampaignsPage'
import { PostsPage as AdminPostsPage } from '@/pages/admin/PostsPage'
import { PublicationsPage } from '@/pages/admin/PublicationsPage'
import { StopWordsPage } from '@/pages/admin/StopWordsPage'
import { UserPage } from '@/pages/admin/UserPage'
import { UsersPage } from '@/pages/admin/UsersPage'
import { AiPage } from '@/pages/ai/AiPage'
import { BillingPage } from '@/pages/billing/BillingPage'
import { AccountStatsPage } from '@/pages/analytics/AccountStatsPage'
import { AnalyticsPage } from '@/pages/analytics/AnalyticsPage'
import { CampaignStatsPage } from '@/pages/analytics/CampaignStatsPage'
import { ChatStatsPage } from '@/pages/analytics/ChatStatsPage'
import { AccountPage } from '@/pages/accounts/AccountPage'
import { AccountsPage } from '@/pages/accounts/AccountsPage'
import { CampaignChatPage } from '@/pages/campaigns/CampaignChatPage'
import { CampaignFormPage } from '@/pages/campaigns/CampaignForm'
import { CampaignPage } from '@/pages/campaigns/CampaignPage'
import { CampaignsPage } from '@/pages/campaigns/CampaignsPage'
import { ChatsPage } from '@/pages/chats/ChatsPage'
import { DashboardPage } from '@/pages/DashboardPage'
import { FaqPage } from '@/pages/FaqPage'
import { HistoryPage } from '@/pages/history/HistoryPage'
import { GroupPage } from '@/pages/interaction/GroupPage'
import { InteractionPage } from '@/pages/interaction/InteractionPage'
import { NewGroupPage } from '@/pages/interaction/NewGroupPage'
import { JoiningPage } from '@/pages/joining/JoiningPage'
import { LandingPage } from '@/pages/landing/LandingPage'
import { LegalPage } from '@/pages/legal/LegalPage'
import { LoginPage } from '@/pages/LoginPage'
import { NotFoundPage } from '@/pages/NotFoundPage'
import { BatchPage } from '@/pages/profiles/BatchPage'
import { NewProfilesPage } from '@/pages/profiles/NewProfilesPage'
import { ProfilesPage } from '@/pages/profiles/ProfilesPage'
import { MediaPage } from '@/pages/posts/MediaPage'
import { PostEditorPage } from '@/pages/posts/PostEditorPage'
import { PostsPage } from '@/pages/posts/PostsPage'
import { RegisterPage } from '@/pages/RegisterPage'
import { SettingsPage } from '@/pages/SettingsPage'

function Splash() {
  const { t } = useTranslation()
  return (
    <div className="flex min-h-dvh items-center justify-center text-sm text-muted-foreground" role="status">
      {t('common.loading')}
    </div>
  )
}

/** Pages of a logged-in user; others go to the login page and come back afterwards. A visitor opening `/` sees the
 * public landing page instead (ADR-032). */
function RequireAuth() {
  const { status, loggedOut } = useAuth()
  const location = useLocation()
  if (status === 'loading') return <Splash />
  // An expired session comes back to the same page after logging in again; an explicit log out starts afresh.
  if (status === 'anonymous' && location.pathname === '/') return <LandingPage />
  if (status === 'anonymous') return <Navigate to="/login" replace state={loggedOut ? undefined : { from: location.pathname }} />
  return <Outlet />
}

/** Login and registration: a logged-in user is sent on to where they wanted to go. */
function GuestOnly() {
  const { status, user } = useAuth()
  const location = useLocation()
  if (status === 'loading') return <Splash />
  if (status === 'authenticated') {
    const from = (location.state as { from?: string } | null)?.from
    return <Navigate to={landingPath(from, user?.role)} replace />
  }
  return <Outlet />
}

export default function App() {
  return (
    <Routes>
      {/* Public documents: open to everyone, logged in or not. */}
      <Route path="/terms" element={<LegalPage doc="terms" />} />
      <Route path="/privacy" element={<LegalPage doc="privacy" />} />
      <Route element={<GuestOnly />}>
        <Route path="/login" element={<LoginPage />} />
        <Route path="/register" element={<RegisterPage />} />
      </Route>
      <Route element={<RequireAuth />}>
        <Route element={<AppShell />}>
          <Route index element={<DashboardPage />} />
          <Route path="accounts" element={<AccountsPage />} />
          <Route path="accounts/:id" element={<AccountPage />} />
          <Route path="chats" element={<ChatsPage />} />
          <Route path="joining" element={<JoiningPage />} />
          <Route path="catalog" element={<CatalogPage />} />
          <Route path="posts" element={<PostsPage />} />
          <Route path="posts/new" element={<PostEditorPage />} />
          <Route path="posts/media" element={<MediaPage />} />
          <Route path="posts/:id" element={<PostEditorPage />} />
          <Route path="ai" element={<AiPage />} />
          <Route path="campaigns" element={<CampaignsPage />} />
          <Route path="campaigns/new" element={<CampaignFormPage />} />
          <Route path="campaigns/ai" element={<CampaignChatPage />} />
          <Route path="campaigns/ai/:chatId" element={<CampaignChatPage />} />
          <Route path="campaigns/:id" element={<CampaignPage />} />
          <Route path="campaigns/:id/edit" element={<CampaignFormPage />} />
          <Route path="history" element={<HistoryPage />} />
          <Route path="interaction" element={<InteractionPage />} />
          <Route path="interaction/new" element={<NewGroupPage />} />
          <Route path="interaction/:id" element={<GroupPage />} />
          <Route path="profiles" element={<ProfilesPage />} />
          <Route path="profiles/new" element={<NewProfilesPage />} />
          <Route path="profiles/:id" element={<BatchPage />} />
          <Route path="analytics" element={<Navigate to="/analytics/accounts" replace />} />
          <Route path="analytics/accounts/:id" element={<AccountStatsPage />} />
          <Route path="analytics/chats/:id" element={<ChatStatsPage />} />
          <Route path="analytics/campaigns/:id" element={<CampaignStatsPage />} />
          <Route path="analytics/:tab" element={<AnalyticsPage />} />
          <Route path="admin" element={<AdminLayout />}>
            <Route index element={<Navigate to="/admin/overview" replace />} />
            <Route path="audit" element={<AuditPage />} />
            <Route path="overview" element={<OverviewPage />} />
            <Route path="users" element={<UsersPage />} />
            <Route path="settings" element={<AdminSettingsPage />} />
            <Route path="moderation" element={<ModerationLayout />}>
              <Route index element={<Navigate to="/admin/moderation/accounts" replace />} />
              <Route path="accounts" element={<AdminAccountsPage />} />
              <Route path="accounts/:id" element={<AdminAccountPage />} />
              <Route path="posts" element={<AdminPostsPage />} />
              <Route path="campaigns" element={<AdminCampaignsPage />} />
              <Route path="publications" element={<PublicationsPage />} />
              <Route path="stop-words" element={<StopWordsPage />} />
            </Route>
            <Route path="users/:id" element={<UserPage />} />
            <Route path="catalog" element={<CatalogAdminPage />} />
            <Route path="tasks" element={<OwnerOnly><OwnerTasksPage /></OwnerOnly>} />
            <Route path="tasks/new" element={<OwnerOnly><OwnerTaskForm /></OwnerOnly>} />
            <Route path="tasks/:id" element={<OwnerOnly><OwnerTaskPage /></OwnerOnly>} />
            <Route path="tasks/:id/edit" element={<OwnerOnly><OwnerTaskForm /></OwnerOnly>} />
            <Route path="*" element={<NotFoundPage />} />
          </Route>
          <Route path="billing" element={<BillingPage />} />
          <Route path="faq" element={<FaqPage />} />
          <Route path="settings" element={<SettingsPage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Route>
      </Route>
    </Routes>
  )
}
