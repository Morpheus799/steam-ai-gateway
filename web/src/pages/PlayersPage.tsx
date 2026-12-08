import { useMemo, useState, type FormEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Ban,
  DollarSign,
  ExternalLink,
  FlaskConical,
  Loader2,
  Plus,
  RefreshCw,
  Search,
  ShieldCheck,
  ShieldOff,
  User,
} from 'lucide-react';
import { toast } from 'sonner';

import { ActiveBadge } from '@/components/StatusBadges';
import { Badge } from '@/components/ui/badge';
import { Button, buttonVariants } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { EmptyState, PaginationBar } from '@/components/ui/data-helpers';
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input, Label, NativeSelect, Textarea } from '@/components/ui/input';
import { Switch } from '@/components/ui/switch';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { ApiError, apiRequest, buildQueryString } from '@/lib/api';
import { cn, formatDateTime, formatInt, formatUsd, parsePositiveInt, toNumber } from '@/lib/utils';
import type {
  BanType,
  PaginatedResponse,
  PlayerBanCreatePayload,
  PlayerBanItem,
  PlayerItem,
  PlayerSortField,
  PlayerUpdatePayload,
} from '@/types/api';

const DURATION_PRESETS = [
  { label: '10 分钟', seconds: 600 },
  { label: '1 小时', seconds: 3600 },
  { label: '24 小时', seconds: 86400 },
  { label: '7 天', seconds: 604800 },
  { label: '30 天', seconds: 2592000 },
];

function PlayerAvatar({
  avatarUrl,
  personaName,
  steamId,
  isMock,
}: {
  avatarUrl: string | null;
  personaName: string | null;
  steamId: string;
  isMock: boolean;
}) {
  const [imgFailed, setImgFailed] = useState(false);

  if (!isMock && avatarUrl && !imgFailed) {
    return (
      <img
        src={avatarUrl}
        alt={personaName || steamId}
        referrerPolicy="no-referrer"
        onError={() => setImgFailed(true)}
        className="h-8 w-8 shrink-0 rounded-md border border-border bg-muted object-cover"
      />
    );
  }
  return (
    <div
      className={cn(
        'flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-border',
        isMock ? 'bg-amber-500/10 text-amber-500' : 'bg-muted text-muted-foreground',
      )}
      title={isMock ? '测试 SteamID（环境变量配置）' : 'Steam 头像暂不可用'}
    >
      {isMock ? <FlaskConical className="h-4 w-4" /> : <User className="h-4 w-4" />}
    </div>
  );
}

export function PlayersPage() {
  const queryClient = useQueryClient();
  const [activeTab, setActiveTab] = useState<'players' | 'bans'>('players');

  // Players filters
  const [pAppId, setPAppId] = useState('');
  const [pSteamId, setPSteamId] = useState('');
  const [pActive, setPActive] = useState('');
  const [pSortBy, setPSortBy] = useState<PlayerSortField>('total_cost_usd');
  const [pPage, setPPage] = useState(1);

  // Bans filters
  const [bAppId, setBAppId] = useState('');
  const [bSteamId, setBSteamId] = useState('');
  const [bActive, setBActive] = useState('true');
  const [bType, setBType] = useState('');
  const [bPage, setBPage] = useState(1);

  // Edit quota dialog
  const [quotaTarget, setQuotaTarget] = useState<PlayerItem | null>(null);
  const [quotaInput, setQuotaInput] = useState('');

  // Create ban dialog
  const [banDialogOpen, setBanDialogOpen] = useState(false);
  const [banAppId, setBanAppId] = useState('');
  const [banSteamId, setBanSteamId] = useState('');
  const [banType, setBanType] = useState<BanType>('temporary');
  const [banDuration, setBanDuration] = useState('3600');
  const [banReason, setBanReason] = useState('');

  const playerParams = useMemo(
    () => ({
      app_id: parsePositiveInt(pAppId),
      steam_id: pSteamId.trim() || undefined,
      is_active: pActive === '' ? undefined : pActive === 'true',
      sort_by: pSortBy,
      page: pPage,
      page_size: 20,
    }),
    [pAppId, pSteamId, pActive, pSortBy, pPage],
  );

  const banParams = useMemo(
    () => ({
      app_id: parsePositiveInt(bAppId),
      steam_id: bSteamId.trim() || undefined,
      is_active: bActive === '' ? undefined : bActive === 'true',
      ban_type: bType || undefined,
      page: bPage,
      page_size: 20,
    }),
    [bAppId, bSteamId, bActive, bType, bPage],
  );

  const playersQuery = useQuery({
    queryKey: ['players', playerParams],
    queryFn: () =>
      apiRequest<PaginatedResponse<PlayerItem>>(
        `/api/admin/players${buildQueryString(playerParams)}`,
      ),
  });

  const refreshProfilesMutation = useMutation({
    mutationFn: () =>
      apiRequest<PaginatedResponse<PlayerItem>>(
        `/api/admin/players${buildQueryString({ ...playerParams, refresh_profiles: true })}`,
      ),
    onSuccess: (fresh) => {
      queryClient.setQueryData(['players', playerParams], fresh);
      toast.success('已从 Steam 服务端同步当前页玩家头像与昵称');
    },
    onError: (err) => {
      toast.error(err instanceof ApiError ? err.message : '同步 Steam 资料失败');
    },
  });

  const bansQuery = useQuery({
    queryKey: ['bans', banParams],
    queryFn: () =>
      apiRequest<PaginatedResponse<PlayerBanItem>>(
        `/api/admin/bans${buildQueryString(banParams)}`,
      ),
  });

  const updatePlayerMutation = useMutation({
    mutationFn: ({ id, payload }: { id: number; payload: PlayerUpdatePayload }) =>
      apiRequest<PlayerItem>(`/api/admin/players/${id}`, {
        method: 'PATCH',
        body: payload,
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['players'] });
      toast.success('玩家状态或额度已更新');
      setQuotaTarget(null);
    },
    onError: (err) => {
      toast.error(err instanceof ApiError ? err.message : '更新玩家信息失败');
    },
  });

  const createBanMutation = useMutation({
    mutationFn: () => {
      const appNum = Number(banAppId.trim());
      if (!Number.isInteger(appNum) || appNum < 1) {
        throw new Error('请输入有效的正整数 AppID');
      }
      if (!banSteamId.trim()) {
        throw new Error('请输入 SteamID');
      }
      if (!banReason.trim()) {
        throw new Error('请输入封禁原因');
      }
      const payload: PlayerBanCreatePayload = {
        app_id: appNum,
        steam_id: banSteamId.trim(),
        ban_type: banType,
        reason: banReason.trim(),
      };
      if (banType === 'temporary') {
        const sec = Number(banDuration);
        if (!Number.isInteger(sec) || sec < 60) {
          throw new Error('临时封禁时长必须为大于等于 60 的整数秒');
        }
        payload.duration_seconds = sec;
      }
      return apiRequest<PlayerBanItem>('/api/admin/bans', {
        method: 'POST',
        body: payload,
      });
    },
    onSuccess: () => {
      toast.success('封禁已生效并同步写入 Redis 黑名单');
      setBanDialogOpen(false);
      setBanReason('');
      queryClient.invalidateQueries({ queryKey: ['bans'] });
      queryClient.invalidateQueries({ queryKey: ['players'] });
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : '创建封禁失败');
    },
  });

  const unbanMutation = useMutation({
    mutationFn: (banId: number) =>
      apiRequest(`/api/admin/bans/${banId}/unban`, { method: 'POST' }),
    onSuccess: () => {
      toast.success('已解除该玩家封禁并清除 Redis 黑名单');
      queryClient.invalidateQueries({ queryKey: ['bans'] });
      queryClient.invalidateQueries({ queryKey: ['players'] });
    },
    onError: (err) => {
      toast.error(err instanceof ApiError ? err.message : '解封失败');
    },
  });

  const openQuotaModal = (p: PlayerItem) => {
    setQuotaTarget(p);
    setQuotaInput(p.quota_limit_usd ?? '');
  };

  const openBanForPlayer = (p?: PlayerItem) => {
    setBanAppId(p ? String(p.app_id) : '');
    setBanSteamId(p ? p.steam_id : '');
    setBanType('temporary');
    setBanDuration('3600');
    setBanReason('');
    setBanDialogOpen(true);
  };

  const handleSaveQuota = (e: FormEvent) => {
    e.preventDefault();
    if (!quotaTarget) return;
    const trimmed = quotaInput.trim();
    if (trimmed !== '' && (Number.isNaN(Number(trimmed)) || Number(trimmed) < 0)) {
      toast.error('额度上限必须为非负美元数值或留空');
      return;
    }
    updatePlayerMutation.mutate({
      id: quotaTarget.id,
      payload: { quota_limit_usd: trimmed === '' ? null : trimmed },
    });
  };

  const handleSubmitBan = (e: FormEvent) => {
    e.preventDefault();
    createBanMutation.mutate();
  };

  return (
    <div className="space-y-5">
      <Tabs
        value={activeTab}
        onValueChange={(v) => setActiveTab(v as 'players' | 'bans')}
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <TabsList>
            <TabsTrigger value="players">
              玩家档案 ({playersQuery.data?.total ?? 0})
            </TabsTrigger>
            <TabsTrigger value="bans">
              封禁记录 ({bansQuery.data?.total ?? 0})
            </TabsTrigger>
          </TabsList>

          <Button size="sm" variant="destructive" onClick={() => openBanForPlayer()}>
            <Plus className="h-3.5 w-3.5" />
            新增封禁
          </Button>
        </div>

        {/* Players Tab */}
        <TabsContent value="players" className="space-y-4">
          <Card>
            <CardContent className="flex flex-wrap items-center justify-between gap-3 pt-4">
              <div className="flex flex-wrap items-center gap-2">
                <Input
                  value={pAppId}
                  onChange={(e) => {
                    setPAppId(e.target.value);
                    setPPage(1);
                  }}
                  placeholder="AppID"
                  className="h-8 w-28 text-xs font-mono-num"
                />
                <div className="relative w-56">
                  <Search className="pointer-events-none absolute left-2.5 top-2 h-4 w-4 text-muted-foreground" />
                  <Input
                    value={pSteamId}
                    onChange={(e) => {
                      setPSteamId(e.target.value);
                      setPPage(1);
                    }}
                    placeholder="搜索 SteamID"
                    className="h-8 pl-8 text-xs font-mono-num"
                  />
                </div>
                <NativeSelect
                  value={pActive}
                  onChange={(e) => {
                    setPActive(e.target.value);
                    setPPage(1);
                  }}
                  className="h-8 w-28 text-xs"
                >
                  <option value="">全部状态</option>
                  <option value="true">正常</option>
                  <option value="false">已禁用</option>
                </NativeSelect>
                <NativeSelect
                  value={pSortBy}
                  onChange={(e) => {
                    setPSortBy(e.target.value as PlayerSortField);
                    setPPage(1);
                  }}
                  className="h-8 w-36 text-xs"
                >
                  <option value="total_cost_usd">按累计费用降序</option>
                  <option value="total_requests">按累计请求降序</option>
                  <option value="last_login_at">按最近登录降序</option>
                  <option value="created_at">按创建时间降序</option>
                </NativeSelect>
              </div>
              <div className="flex items-center gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => refreshProfilesMutation.mutate()}
                  disabled={refreshProfilesMutation.isPending || playersQuery.isFetching}
                  title="跳过 Redis 缓存并重新从 Steam 拉取当前页玩家头像与昵称"
                >
                  <RefreshCw
                    className={cn(
                      'h-3.5 w-3.5',
                      refreshProfilesMutation.isPending && 'animate-spin',
                    )}
                  />
                  刷新 Steam 资料
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => playersQuery.refetch()}
                  disabled={playersQuery.isFetching}
                >
                  <RefreshCw
                    className={cn('h-3.5 w-3.5', playersQuery.isFetching && 'animate-spin')}
                  />
                  刷新
                </Button>
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardContent className="p-0">
              {(playersQuery.data?.items.length ?? 0) === 0 ? (
                <EmptyState title="暂无符合条件的玩家记录" className="border-0 rounded-none" />
              ) : (
                <>
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-xs">
                      <thead>
                        <tr className="border-b border-border bg-muted/30 text-muted-foreground">
                          <th className="px-4 py-2.5 font-medium">玩家 / AppID / SteamID</th>
                          <th className="px-3 py-2.5 text-right font-medium">请求数</th>
                          <th className="px-3 py-2.5 text-right font-medium">累计 Token (入 / 出)</th>
                          <th className="px-3 py-2.5 font-medium">费用与额度进度</th>
                          <th className="px-3 py-2.5 font-medium">最近登录</th>
                          <th className="px-3 py-2.5 font-medium">账号状态</th>
                          <th className="px-4 py-2.5 text-right font-medium">操作</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-border">
                        {playersQuery.data?.items.map((p) => {
                          const spent = toNumber(p.total_cost_usd);
                          const limit = p.quota_limit_usd !== null ? toNumber(p.quota_limit_usd) : null;
                          const ratio =
                            limit !== null && limit > 0 ? Math.min(100, (spent / limit) * 100) : null;
                          return (
                            <tr key={p.id} className="hover:bg-muted/30">
                              <td className="px-4 py-3">
                                <div className="flex min-w-[220px] items-center gap-2.5">
                                  <PlayerAvatar
                                    key={p.steam_avatar_url ?? 'fallback'}
                                    avatarUrl={p.steam_avatar_url}
                                    personaName={p.steam_persona_name}
                                    steamId={p.steam_id}
                                    isMock={p.is_mock_player}
                                  />
                                  <div className="min-w-0">
                                    <div className="flex items-center gap-1.5">
                                      <span
                                        className={cn(
                                          'truncate font-medium text-foreground',
                                          !p.steam_persona_name && 'font-mono-num',
                                        )}
                                        title={p.steam_persona_name || p.steam_id}
                                      >
                                        {p.steam_persona_name || p.steam_id}
                                      </span>
                                      {p.is_mock_player ? (
                                        <Badge
                                          variant="outline"
                                          className="shrink-0 px-1.5 py-0 text-[10px]"
                                        >
                                          测试账号
                                        </Badge>
                                      ) : null}
                                    </div>
                                    <div className="truncate text-[11px] text-muted-foreground font-mono-num">
                                      {p.steam_persona_name ? `${p.steam_id} · ` : ''}AppID {p.app_id}
                                    </div>
                                  </div>
                                </div>
                              </td>
                              <td className="px-3 py-3 text-right font-mono-num">
                                {formatInt(p.total_requests)}
                              </td>
                              <td className="px-3 py-3 text-right font-mono-num text-muted-foreground">
                                {formatInt(p.total_prompt_tokens)} /{' '}
                                {formatInt(p.total_completion_tokens)}
                              </td>
                              <td className="px-3 py-3 min-w-[210px]">
                                <div className="flex items-center justify-between text-[11px] font-mono-num">
                                  <span className="font-medium text-foreground">
                                    {formatUsd(p.total_cost_usd)}
                                  </span>
                                  <span className="text-muted-foreground">
                                    {limit !== null ? `/ ${formatUsd(limit, 4)}` : '/ 不限额度'}
                                  </span>
                                </div>
                                {ratio !== null ? (
                                  <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-muted">
                                    <div
                                      style={{ width: `${ratio}%` }}
                                      className={cn(
                                        'h-full rounded-full transition-all',
                                        ratio >= 95
                                          ? 'bg-rose-500'
                                          : ratio >= 75
                                            ? 'bg-amber-500'
                                            : 'bg-primary',
                                      )}
                                    />
                                  </div>
                                ) : null}
                              </td>
                              <td className="px-3 py-3 font-mono-num text-muted-foreground">
                                {formatDateTime(p.last_login_at)}
                              </td>
                              <td className="px-3 py-3">
                                <div className="flex items-center gap-2">
                                  <Switch
                                    checked={p.is_active}
                                    onCheckedChange={(checked) =>
                                      updatePlayerMutation.mutate({
                                        id: p.id,
                                        payload: { is_active: checked },
                                      })
                                    }
                                  />
                                  <ActiveBadge
                                    active={p.is_active}
                                    activeLabel="正常"
                                    inactiveLabel="已禁用"
                                  />
                                </div>
                              </td>
                              <td className="px-4 py-3 text-right">
                                <div className="inline-flex items-center gap-1.5">
                                  <Button
                                    variant="outline"
                                    size="sm"
                                    onClick={() => openQuotaModal(p)}
                                  >
                                    <DollarSign className="h-3.5 w-3.5" />
                                    额度
                                  </Button>
                                  <Button
                                    variant="outline"
                                    size="sm"
                                    className="text-destructive hover:text-destructive"
                                    onClick={() => openBanForPlayer(p)}
                                  >
                                    <Ban className="h-3.5 w-3.5" />
                                    封禁
                                  </Button>
                                  {p.steam_profile_url ? (
                                    <a
                                      href={p.steam_profile_url}
                                      target="_blank"
                                      rel="noopener noreferrer"
                                      title={`打开 ${p.steam_persona_name || p.steam_id} 的 Steam 主页`}
                                      className={buttonVariants({ variant: 'outline', size: 'sm' })}
                                    >
                                      <ExternalLink className="h-3.5 w-3.5" />
                                      Steam 主页
                                    </a>
                                  ) : null}
                                </div>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                  <PaginationBar
                    page={playersQuery.data!.page}
                    pageSize={playersQuery.data!.page_size}
                    total={playersQuery.data!.total}
                    onPageChange={setPPage}
                  />
                </>
              )}
            </CardContent>
          </Card>
        </TabsContent>

        {/* Bans Tab */}
        <TabsContent value="bans" className="space-y-4">
          <Card>
            <CardContent className="flex flex-wrap items-center justify-between gap-3 pt-4">
              <div className="flex flex-wrap items-center gap-2">
                <Input
                  value={bAppId}
                  onChange={(e) => {
                    setBAppId(e.target.value);
                    setBPage(1);
                  }}
                  placeholder="AppID"
                  className="h-8 w-28 text-xs font-mono-num"
                />
                <div className="relative w-56">
                  <Search className="pointer-events-none absolute left-2.5 top-2 h-4 w-4 text-muted-foreground" />
                  <Input
                    value={bSteamId}
                    onChange={(e) => {
                      setBSteamId(e.target.value);
                      setBPage(1);
                    }}
                    placeholder="搜索 SteamID"
                    className="h-8 pl-8 text-xs font-mono-num"
                  />
                </div>
                <NativeSelect
                  value={bActive}
                  onChange={(e) => {
                    setBActive(e.target.value);
                    setBPage(1);
                  }}
                  className="h-8 w-28 text-xs"
                >
                  <option value="">全部状态</option>
                  <option value="true">生效中</option>
                  <option value="false">已失效</option>
                </NativeSelect>
                <NativeSelect
                  value={bType}
                  onChange={(e) => {
                    setBType(e.target.value);
                    setBPage(1);
                  }}
                  className="h-8 w-28 text-xs"
                >
                  <option value="">全部类型</option>
                  <option value="temporary">临时封禁</option>
                  <option value="permanent">永久封禁</option>
                </NativeSelect>
              </div>
              <Button
                variant="outline"
                size="sm"
                onClick={() => bansQuery.refetch()}
                disabled={bansQuery.isFetching}
              >
                <RefreshCw className={cn('h-3.5 w-3.5', bansQuery.isFetching && 'animate-spin')} />
                刷新
              </Button>
            </CardContent>
          </Card>

          <Card>
            <CardContent className="p-0">
              {(bansQuery.data?.items.length ?? 0) === 0 ? (
                <EmptyState title="暂无符合条件的封禁记录" className="border-0 rounded-none" />
              ) : (
                <>
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-xs">
                      <thead>
                        <tr className="border-b border-border bg-muted/30 text-muted-foreground">
                          <th className="px-4 py-2.5 font-medium">AppID / SteamID</th>
                          <th className="px-3 py-2.5 font-medium">封禁类型</th>
                          <th className="px-3 py-2.5 font-medium">原因</th>
                          <th className="px-3 py-2.5 font-medium">操作人</th>
                          <th className="px-3 py-2.5 font-medium">到期时间</th>
                          <th className="px-3 py-2.5 font-medium">生效状态</th>
                          <th className="px-4 py-2.5 text-right font-medium">操作</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-border">
                        {bansQuery.data?.items.map((ban) => (
                          <tr key={ban.id} className="hover:bg-muted/30">
                            <td className="px-4 py-3">
                              <div className="font-mono-num font-medium">{ban.steam_id}</div>
                              <div className="text-[11px] text-muted-foreground font-mono-num">
                                AppID {ban.app_id}
                              </div>
                            </td>
                            <td className="px-3 py-3">
                              <Badge variant={ban.ban_type === 'permanent' ? 'destructive' : 'warning'}>
                                {ban.ban_type === 'permanent' ? '永久封禁' : '临时封禁'}
                              </Badge>
                            </td>
                            <td className="px-3 py-3 max-w-[260px] break-words">{ban.reason}</td>
                            <td className="px-3 py-3 font-mono-num text-muted-foreground">
                              {ban.operator}
                            </td>
                            <td className="px-3 py-3 font-mono-num text-muted-foreground">
                              {ban.expire_at ? formatDateTime(ban.expire_at) : '永久'}
                            </td>
                            <td className="px-3 py-3">
                              <Badge variant={ban.is_active ? 'destructive' : 'secondary'}>
                                {ban.is_active ? '生效中' : '已解除'}
                              </Badge>
                            </td>
                            <td className="px-4 py-3 text-right">
                              {ban.is_active ? (
                                <Button
                                  variant="outline"
                                  size="sm"
                                  disabled={unbanMutation.isPending}
                                  onClick={() => unbanMutation.mutate(ban.id)}
                                >
                                  <ShieldCheck className="h-3.5 w-3.5" />
                                  解封
                                </Button>
                              ) : (
                                <span className="text-muted-foreground">-</span>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  <PaginationBar
                    page={bansQuery.data!.page}
                    pageSize={bansQuery.data!.page_size}
                    total={bansQuery.data!.total}
                    onPageChange={setBPage}
                  />
                </>
              )}
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>

      {/* Edit Player Quota Modal */}
      <Dialog open={quotaTarget !== null} onOpenChange={(open) => !open && setQuotaTarget(null)}>
        <DialogContent mode="modal">
          <DialogHeader>
            <DialogTitle>调整玩家费用上限</DialogTitle>
            <DialogDescription className="font-mono-num">
              {quotaTarget?.steam_persona_name ? `${quotaTarget.steam_persona_name} · ` : ''}
              AppID {quotaTarget?.app_id} · SteamID {quotaTarget?.steam_id}
            </DialogDescription>
          </DialogHeader>
          <form onSubmit={handleSaveQuota}>
            <DialogBody className="space-y-3">
              <div className="rounded-lg border border-border bg-muted/40 px-3 py-2 text-xs font-mono-num">
                当前累计已消耗：{formatUsd(quotaTarget?.total_cost_usd)}
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="quota-input">费用上限 (USD，留空表示不限制)</Label>
                <Input
                  id="quota-input"
                  value={quotaInput}
                  onChange={(e) => setQuotaInput(e.target.value)}
                  placeholder="例如 5.000000，留空清空上限"
                  className="font-mono-num"
                />
              </div>
            </DialogBody>
            <DialogFooter>
              <Button variant="outline" onClick={() => setQuotaTarget(null)}>
                取消
              </Button>
              <Button type="submit" disabled={updatePlayerMutation.isPending}>
                {updatePlayerMutation.isPending ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : null}
                保存额度
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      {/* Create Ban Modal */}
      <Dialog open={banDialogOpen} onOpenChange={setBanDialogOpen}>
        <DialogContent mode="modal">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <ShieldOff className="h-4 w-4 text-destructive" />
              新增玩家封禁
            </DialogTitle>
            <DialogDescription>
              调用 BanService 同步写入数据库与 Redis 黑名单，封禁后该玩家现有 JWT 即刻失效。
            </DialogDescription>
          </DialogHeader>
          <form onSubmit={handleSubmitBan}>
            <DialogBody className="space-y-4">
              <div className="grid grid-cols-2 gap-3">
                <div className="space-y-1.5">
                  <Label htmlFor="ban-appid">AppID *</Label>
                  <Input
                    id="ban-appid"
                    required
                    type="number"
                    min={1}
                    value={banAppId}
                    onChange={(e) => setBanAppId(e.target.value)}
                    placeholder="例如 480"
                    className="font-mono-num"
                  />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="ban-steamid">SteamID *</Label>
                  <Input
                    id="ban-steamid"
                    required
                    value={banSteamId}
                    onChange={(e) => setBanSteamId(e.target.value)}
                    placeholder="76561198..."
                    className="font-mono-num"
                  />
                </div>
              </div>

              <div className="space-y-1.5">
                <Label htmlFor="ban-type">封禁类型</Label>
                <NativeSelect
                  id="ban-type"
                  value={banType}
                  onChange={(e) => setBanType(e.target.value as BanType)}
                >
                  <option value="temporary">临时封禁（到期自动解除）</option>
                  <option value="permanent">永久封禁（同步停用玩家账号）</option>
                </NativeSelect>
              </div>

              {banType === 'temporary' ? (
                <div className="space-y-2">
                  <Label htmlFor="ban-duration">封禁时长（秒，≥ 60）</Label>
                  <Input
                    id="ban-duration"
                    type="number"
                    min={60}
                    value={banDuration}
                    onChange={(e) => setBanDuration(e.target.value)}
                    className="font-mono-num"
                  />
                  <div className="flex flex-wrap gap-1.5">
                    {DURATION_PRESETS.map((p) => (
                      <Button
                        key={p.seconds}
                        type="button"
                        variant={banDuration === String(p.seconds) ? 'default' : 'outline'}
                        size="sm"
                        onClick={() => setBanDuration(String(p.seconds))}
                      >
                        {p.label}
                      </Button>
                    ))}
                  </div>
                </div>
              ) : null}

              <div className="space-y-1.5">
                <Label htmlFor="ban-reason">封禁原因 *</Label>
                <Textarea
                  id="ban-reason"
                  required
                  rows={3}
                  value={banReason}
                  onChange={(e) => setBanReason(e.target.value)}
                  placeholder="请输入封禁原因（记录至审计与黑名单）"
                />
              </div>
            </DialogBody>
            <DialogFooter>
              <Button variant="outline" onClick={() => setBanDialogOpen(false)}>
                取消
              </Button>
              <Button type="submit" variant="destructive" disabled={createBanMutation.isPending}>
                {createBanMutation.isPending ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : null}
                确认封禁
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}
