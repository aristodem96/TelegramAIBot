import {
  BarChart3,
  Bot,
  CreditCard,
  FileText,
  History,
  Home,
  type LucideIcon,
  Megaphone,
  MessagesSquare,
  Settings,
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
}

export const NAV: NavItem[] = [
  { key: 'dashboard', path: '/', icon: Home, ready: true },
  { key: 'accounts', path: '/accounts', icon: Users, ready: false },
  { key: 'chats', path: '/chats', icon: MessagesSquare, ready: false },
  { key: 'joining', path: '/joining', icon: UserPlus, ready: false },
  { key: 'posts', path: '/posts', icon: FileText, ready: false },
  { key: 'ai', path: '/ai', icon: Bot, ready: false },
  { key: 'campaigns', path: '/campaigns', icon: Megaphone, ready: false },
  { key: 'history', path: '/history', icon: History, ready: false },
  { key: 'profiles', path: '/profiles', icon: UserCog, ready: false },
  { key: 'interaction', path: '/interaction', icon: Workflow, ready: false },
  { key: 'analytics', path: '/analytics', icon: BarChart3, ready: false },
  { key: 'billing', path: '/billing', icon: CreditCard, ready: false },
  { key: 'settings', path: '/settings', icon: Settings, ready: true },
]
