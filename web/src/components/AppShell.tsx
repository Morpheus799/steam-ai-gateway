import { useState } from 'react';
import { NavLink, Outlet, useLocation } from 'react-router-dom';
import {
  Activity,
  Database,
  ExternalLink,
  Layers,
  LogOut,
  Monitor,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Puzzle,
  ScrollText,
  Server,
  Settings,
  Sun,
  Users,
} from 'lucide-react';

import { Button } from '@/components/ui/button';
import { useAuth } from '@/contexts/AuthContext';
import { useTheme, type ThemeMode } from '@/contexts/ThemeContext';
import { SQLADMIN_BASE_PATH } from '@/lib/runtimeConfig';
import { cn } from '@/lib/utils';

const NAV_ITEMS = [
  { to: '/overview', label: '总览看板', icon: Activity },
  { to: '/channels', label: '模型渠道池', icon: Server },
  { to: '/plugins', label: '插件与槽位', icon: Puzzle },
  { to: '/players', label: '玩家与封禁', icon: Users },
  { to: '/logs', label: '调用与审计日志', icon: ScrollText },
  { to: '/settings', label: '系统配置', icon: Settings },
] as const;

const ROUTE_TITLES: Record<string, { title: string; subtitle: string }> = {
  '/overview': { title: '总览看板', subtitle: '跨游戏、插件、槽位与模型维度的请求、Token 与美元费用聚合统计' },
  '/channels': { title: '模型渠道池', subtitle: '多协议上游渠道管理、优先级与权重路由配置及连通性探测' },
  '/plugins': { title: '插件与槽位', subtitle: '插件清单元数据、增量重载、会话策略与槽位模型风控配置' },
  '/players': { title: '玩家与封禁', subtitle: '玩家费用额度管理与数据库 / Redis 黑名单联动封禁' },
  '/logs': { title: '调用与审计日志', subtitle: '单次多槽位调用链路追踪与抽样输入输出原文审计' },
  '/settings': { title: '系统配置', subtitle: '管理员账号密码轮换、全局限流与 Steam / 多模态默认参数热更新' },
};

export function ThemeSwitcher() {
  const { mode, setMode } = useTheme();
  const options: { value: ThemeMode; label: string; icon: typeof Monitor }[] = [
    { value: 'system', label: '跟随系统', icon: Monitor },
    { value: 'light', label: '浅色', icon: Sun },
    { value: 'dark', label: '深色', icon: Moon },
  ];

  return (
    <div
      className="inline-flex items-center rounded-lg border border-border bg-muted/60 p-0.5"
      role="group"
      aria-label="主题切换"
    >
      {options.map((opt) => {
        const Icon = opt.icon;
        const active = mode === opt.value;
        return (
          <button
            key={opt.value}
            type="button"
            title={opt.label}
            onClick={() => setMode(opt.value)}
            className={cn(
              'inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs font-medium transition-colors cursor-pointer',
              active
                ? 'bg-card text-foreground shadow-2xs'
                : 'text-muted-foreground hover:text-foreground',
            )}
          >
            <Icon className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">{opt.label}</span>
          </button>
        );
      })}
    </div>
  );
}

export function AppShell() {
  const { admin, logout } = useAuth();
  const location = useLocation();
  const [collapsed, setCollapsed] = useState(false);

  const meta = ROUTE_TITLES[location.pathname] ?? ROUTE_TITLES['/overview'];

  return (
    <div className="flex min-h-screen bg-background text-foreground">
      {/* Left Sidebar */}
      <aside
        className={cn(
          'sticky top-0 flex h-screen shrink-0 flex-col border-r border-sidebar-border bg-sidebar transition-[width] duration-200',
          collapsed ? 'w-16' : 'w-60',
        )}
      >
        <div className="flex h-14 items-center justify-between border-b border-sidebar-border px-3">
          <div className={cn('flex items-center gap-2.5 overflow-hidden', collapsed && 'mx-auto')}>
            <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-primary text-primary-foreground">
              <Layers className="h-4 w-4" />
            </div>
            {!collapsed ? (
              <div className="min-w-0">
                <div className="truncate text-sm font-semibold tracking-tight">
                  Steam AI Gateway
                </div>
                <div className="truncate text-[11px] text-muted-foreground">管理控制台</div>
              </div>
            ) : null}
          </div>
          {!collapsed ? (
            <Button
              variant="ghost"
              size="icon"
              onClick={() => setCollapsed(true)}
              title="折叠侧边栏"
              className="h-7 w-7 text-muted-foreground"
            >
              <PanelLeftClose className="h-4 w-4" />
            </Button>
          ) : null}
        </div>

        <nav className="flex-1 space-y-1 overflow-y-auto p-2">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            return (
              <NavLink
                key={item.to}
                to={item.to}
                title={collapsed ? item.label : undefined}
                className={({ isActive }) =>
                  cn(
                    'flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm font-medium transition-colors',
                    collapsed && 'justify-center px-0',
                    isActive
                      ? 'bg-primary/12 text-primary'
                      : 'text-muted-foreground hover:bg-accent hover:text-foreground',
                  )
                }
              >
                <Icon className="h-4 w-4 shrink-0" />
                {!collapsed ? <span className="truncate">{item.label}</span> : null}
              </NavLink>
            );
          })}
        </nav>

        <div className="border-t border-sidebar-border p-2 space-y-1">
          <a
            href={`${SQLADMIN_BASE_PATH}/`}
            target="_blank"
            rel="noreferrer"
            title={collapsed ? 'SQLAdmin 底层数据表' : undefined}
            className={cn(
              'flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-xs font-medium text-muted-foreground transition-colors hover:bg-accent hover:text-foreground',
              collapsed && 'justify-center px-0',
            )}
          >
            <Database className="h-4 w-4 shrink-0" />
            {!collapsed ? (
              <>
                <span className="flex-1 truncate">SQLAdmin 数据表</span>
                <ExternalLink className="h-3 w-3 opacity-60" />
              </>
            ) : null}
          </a>
          {collapsed ? (
            <Button
              variant="ghost"
              size="icon"
              onClick={() => setCollapsed(false)}
              title="展开侧边栏"
              className="mx-auto flex h-8 w-8 text-muted-foreground"
            >
              <PanelLeftOpen className="h-4 w-4" />
            </Button>
          ) : null}
        </div>
      </aside>

      {/* Main Column */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-14 items-center justify-between gap-4 border-b border-border bg-card/85 px-6 backdrop-blur-md">
          <div className="min-w-0">
            <h1 className="truncate text-base font-semibold tracking-tight">{meta.title}</h1>
            <p className="hidden truncate text-xs text-muted-foreground md:block">
              {meta.subtitle}
            </p>
          </div>
          <div className="flex shrink-0 items-center gap-3">
            <ThemeSwitcher />
            <div className="hidden items-center gap-2 border-l border-border pl-3 text-xs sm:flex">
              <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-primary/15 font-semibold text-primary">
                {(admin?.username ?? 'A').slice(0, 1).toUpperCase()}
              </span>
              <span className="font-medium text-foreground">{admin?.username}</span>
            </div>
            <Button
              variant="outline"
              size="sm"
              onClick={logout}
              title="退出登录"
            >
              <LogOut className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">退出</span>
            </Button>
          </div>
        </header>

        <main className="mx-auto w-full max-w-[1440px] flex-1 p-6">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
