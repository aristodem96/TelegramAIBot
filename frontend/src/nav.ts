import {
  BarChart3,
  Bot,
  CircleHelp,
  Compass,
  CreditCard,
  Crown,
  FileText,
  History,
  LibraryBig,
  Home,
  type LucideIcon,
  Megaphone,
  MessageSquareReply,
  MessagesSquare,
  Settings,
  Shield,
  UserCog,
  UserPlus,
  Users,
  Workflow,
} from 'lucide-react'

export type NavItem = {
  key: string // i18n: nav.<key>
  path: string
  icon: LucideIcon
  ready: boolean // sections appear as their roadmap steps are done (4.2 …)
  roles?: ('admin' | 'owner')[] // shown only to these roles (the admin area, Phase 7)
}

export const NAV: NavItem[] = [
  { key: 'dashboard', path: '/', icon: Home, ready: true },
  { key: 'accounts', path: '/accounts', icon: Users, ready: true },
  { key: 'chats', path: '/chats', icon: MessagesSquare, ready: true },
  { key: 'discovery', path: '/discovery', icon: Compass, ready: true },
  { key: 'joining', path: '/joining', icon: UserPlus, ready: true },
  { key: 'catalog', path: '/catalog', icon: LibraryBig, ready: true },
  { key: 'posts', path: '/posts', icon: FileText, ready: true },
  { key: 'ai', path: '/ai', icon: Bot, ready: true },
  { key: 'campaigns', path: '/campaigns', icon: Megaphone, ready: true },
  { key: 'autoReplies', path: '/auto-replies', icon: MessageSquareReply, ready: true },
  { key: 'history', path: '/history', icon: History, ready: true },
  { key: 'premium', path: '/premium', icon: Crown, ready: true },
  { key: 'profiles', path: '/profiles', icon: UserCog, ready: true },
  { key: 'interaction', path: '/interaction', icon: Workflow, ready: true },
  { key: 'analytics', path: '/analytics', icon: BarChart3, ready: true },
  { key: 'billing', path: '/billing', icon: CreditCard, ready: true },
  { key: 'admin', path: '/admin', icon: Shield, ready: true, roles: ['admin', 'owner'] },
  { key: 'faq', path: '/faq', icon: CircleHelp, ready: true },
  { key: 'settings', path: '/settings', icon: Settings, ready: true },
]
