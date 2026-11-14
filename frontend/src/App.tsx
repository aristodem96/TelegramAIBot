import { lazy, Suspense, type ComponentType } from 'react'
import { Navigate, Outlet, Route, Routes, useLocation } from 'react-router-dom'
import { useTranslation } from 'react-i18next'

import { landingPath } from '@/auth/landing'
import { useAuth } from '@/auth/store'
import { LandingPage } from '@/pages/landing/LandingPage'
import { LegalPage } from '@/pages/legal/LegalPage'
import { LoginPage } from '@/pages/LoginPage'
import { RegisterPage } from '@/pages/RegisterPage'

/** A page loaded on first use: the public pages (landing, sign-in, documents) do not carry the panel's code. */
function page<K extends string>(load: () => Promise<Record<K, ComponentType<any>>>, name: K) {
  return lazy(() => load().then((m) => ({ default: m[name] })))
}

const AppShell = page(() => import('@/components/AppShell'), 'AppShell')
const AdminLayout = page(() => import('@/pages/admin/AdminLayout'), 'AdminLayout')
const OwnerOnly = page(() => import('@/pages/admin/AdminLayout'), 'OwnerOnly')
const AuditPage = page(() => import('@/pages/admin/AuditPage'), 'AuditPage')
const OverviewPage = page(() => import('@/pages/admin/OverviewPage'), 'OverviewPage')
const OwnerTaskForm = page(() => import('@/pages/admin/OwnerTaskForm'), 'OwnerTaskForm')
const OwnerTaskPage = page(() => import('@/pages/admin/OwnerTaskPage'), 'OwnerTaskPage')
const OwnerTasksPage = page(() => import('@/pages/admin/OwnerTasksPage'), 'OwnerTasksPage')
const LinksPage = page(() => import('@/pages/admin/LinksPage'), 'LinksPage')
const LinkPage = page(() => import('@/pages/admin/LinkPage'), 'LinkPage')
const ServerPage = page(() => import('@/pages/admin/ServerPage'), 'ServerPage')
const CatalogAdminPage = page(() => import('@/pages/admin/CatalogAdminPage'), 'CatalogAdminPage')
const CatalogPage = page(() => import('@/pages/catalog/CatalogPage'), 'CatalogPage')
const ModerationLayout = page(() => import('@/pages/admin/ModerationLayout'), 'ModerationLayout')
const AdminSettingsPage = page(() => import('@/pages/admin/SettingsPage'), 'SettingsPage')
const AdminAccountPage = page(() => import('@/pages/admin/AdminAccountPage'), 'AdminAccountPage')
const AdminAccountsPage = page(() => import('@/pages/admin/AccountsPage'), 'AccountsPage')
const AdminCampaignsPage = page(() => import('@/pages/admin/CampaignsPage'), 'CampaignsPage')
const AdminPostsPage = page(() => import('@/pages/admin/PostsPage'), 'PostsPage')
const PublicationsPage = page(() => import('@/pages/admin/PublicationsPage'), 'PublicationsPage')
const StopWordsPage = page(() => import('@/pages/admin/StopWordsPage'), 'StopWordsPage')
const UserPage = page(() => import('@/pages/admin/UserPage'), 'UserPage')
const UsersPage = page(() => import('@/pages/admin/UsersPage'), 'UsersPage')
const AiPage = page(() => import('@/pages/ai/AiPage'), 'AiPage')
const BillingPage = page(() => import('@/pages/billing/BillingPage'), 'BillingPage')
const AccountStatsPage = page(() => import('@/pages/analytics/AccountStatsPage'), 'AccountStatsPage')
const AnalyticsPage = page(() => import('@/pages/analytics/AnalyticsPage'), 'AnalyticsPage')
const CampaignStatsPage = page(() => import('@/pages/analytics/CampaignStatsPage'), 'CampaignStatsPage')
const ChatStatsPage = page(() => import('@/pages/analytics/ChatStatsPage'), 'ChatStatsPage')
const AccountPage = page(() => import('@/pages/accounts/AccountPage'), 'AccountPage')
const AccountsPage = page(() => import('@/pages/accounts/AccountsPage'), 'AccountsPage')
const CampaignChatPage = page(() => import('@/pages/campaigns/CampaignChatPage'), 'CampaignChatPage')
const CampaignFormPage = page(() => import('@/pages/campaigns/CampaignForm'), 'CampaignFormPage')
const CampaignPage = page(() => import('@/pages/campaigns/CampaignPage'), 'CampaignPage')
const CampaignsPage = page(() => import('@/pages/campaigns/CampaignsPage'), 'CampaignsPage')
const AutoRepliesPage = page(() => import('@/pages/autoReplies/AutoRepliesPage'), 'AutoRepliesPage')
const ChatsPage = page(() => import('@/pages/chats/ChatsPage'), 'ChatsPage')
const PremiumPage = page(() => import('@/pages/premium/PremiumPage'), 'PremiumPage')
const DiscoveryPage = page(() => import('@/pages/discovery/DiscoveryPage'), 'DiscoveryPage')
const DashboardPage = page(() => import('@/pages/DashboardPage'), 'DashboardPage')
const FaqPage = page(() => import('@/pages/FaqPage'), 'FaqPage')
const HistoryPage = page(() => import('@/pages/history/HistoryPage'), 'HistoryPage')
const GroupPage = page(() => import('@/pages/interaction/GroupPage'), 'GroupPage')
const InteractionPage = page(() => import('@/pages/interaction/InteractionPage'), 'InteractionPage')
const NewGroupPage = page(() => import('@/pages/interaction/NewGroupPage'), 'NewGroupPage')
const JoiningPage = page(() => import('@/pages/joining/JoiningPage'), 'JoiningPage')
const NotFoundPage = page(() => import('@/pages/NotFoundPage'), 'NotFoundPage')
const BatchPage = page(() => import('@/pages/profiles/BatchPage'), 'BatchPage')
const NewProfilesPage = page(() => import('@/pages/profiles/NewProfilesPage'), 'NewProfilesPage')
const ProfilesPage = page(() => import('@/pages/profiles/ProfilesPage'), 'ProfilesPage')
const MediaPage = page(() => import('@/pages/posts/MediaPage'), 'MediaPage')
const PostEditorPage = page(() => import('@/pages/posts/PostEditorPage'), 'PostEditorPage')
const PostsPage = page(() => import('@/pages/posts/PostsPage'), 'PostsPage')
const SettingsPage = page(() => import('@/pages/SettingsPage'), 'SettingsPage')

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
    <Suspense fallback={<Splash />}>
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
            <Route path="chats/folders" element={<ChatsPage />} />
            <Route path="discovery" element={<DiscoveryPage />} />
            <Route path="premium" element={<PremiumPage />} />
            <Route path="joining" element={<JoiningPage />} />
            <Route path="catalog" element={<CatalogPage />} />
            <Route path="posts" element={<PostsPage />} />
            <Route path="posts/new" element={<PostEditorPage />} />
            <Route path="posts/media" element={<MediaPage />} />
            <Route path="posts/:id" element={<PostEditorPage />} />
            <Route path="ai" element={<AiPage />} />
            <Route path="campaigns" element={<CampaignsPage />} />
            <Route path="auto-replies" element={<AutoRepliesPage />} />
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
              <Route path="links" element={<LinksPage />} />
              <Route path="server" element={<OwnerOnly><ServerPage /></OwnerOnly>} />
              <Route path="links/:id" element={<LinkPage />} />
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
    </Suspense>
  )
}
