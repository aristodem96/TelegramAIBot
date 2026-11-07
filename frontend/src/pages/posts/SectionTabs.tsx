import { useTranslation } from 'react-i18next'
import { NavLink } from 'react-router-dom'

/** "Posts" and "Media library" share one menu item; this switches between them. */
export function SectionTabs() {
  const { t } = useTranslation()
  const cls = ({ isActive }: { isActive: boolean }) =>
    `rounded-md px-3 py-1.5 text-sm font-medium ${isActive ? 'bg-secondary text-secondary-foreground' : 'text-muted-foreground hover:text-foreground'}`
  return (
    <nav className="flex gap-1" aria-label={t('nav.posts')}>
      <NavLink to="/posts" end className={cls}>
        {t('posts.tabPosts')}
      </NavLink>
      <NavLink to="/posts/media" className={cls}>
        {t('posts.tabMedia')}
      </NavLink>
    </nav>
  )
}
