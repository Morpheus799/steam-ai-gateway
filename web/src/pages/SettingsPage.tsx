import { useEffect, useState, type FormEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Info,
  KeyRound,
  Loader2,
  RefreshCw,
  RotateCcw,
  Save,
  Shield,
  ShieldAlert,
  SlidersHorizontal,
  Unlock,
} from 'lucide-react';
import { toast } from 'sonner';

import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input, Label } from '@/components/ui/input';
import { Switch } from '@/components/ui/switch';
import { useAuth } from '@/contexts/AuthContext';
import { ApiError, apiRequest, buildQueryString } from '@/lib/api';
import { cn } from '@/lib/utils';
import type {
  AdminCredentialsUpdatePayload,
  AdminCredentialsUpdateResponse,
  LockedIpListResponse,
  SystemSettingsResponse,
  SystemSettingsUpdatePayload,
} from '@/types/api';

function formatMiB(bytesStr: string): string {
  const num = Number(bytesStr);
  if (!Number.isFinite(num) || num <= 0) return '-';
  return `${(num / (1024 * 1024)).toFixed(2)} MiB`;
}

const NUMERIC_PARAM_KEYS = [
  'steam_api_timeout_seconds',
  'jwt_expire_seconds',
  'admin_jwt_expire_seconds',
  'rate_limit_rpm_default',
  'rate_limit_tpm_default',
  'cooldown_strike_threshold',
  'cooldown_duration_seconds',
  'audit_sample_rate',
  'max_images_per_request',
  'max_image_bytes',
  'max_audios_per_request',
  'max_audio_bytes',
  'admin_login_max_failures',
  'admin_login_fail_window_seconds',
  'admin_login_lockout_seconds',
  'auth_ip_rpm_limit',
  'default_max_context_bytes',
  'default_max_context_history_turns',
] as const;

type NumericParamKey = (typeof NUMERIC_PARAM_KEYS)[number];
type NumericParamForm = Record<NumericParamKey, string>;

function emptyNumericParams(): NumericParamForm {
  return Object.fromEntries(NUMERIC_PARAM_KEYS.map((k) => [k, ''])) as NumericParamForm;
}

export function SettingsPage() {
  const queryClient = useQueryClient();
  const { replaceSessionToken } = useAuth();

  const settingsQuery = useQuery({
    queryKey: ['system-settings'],
    queryFn: () => apiRequest<SystemSettingsResponse>('/api/admin/settings'),
  });

  const lockedIpsQuery = useQuery({
    queryKey: ['locked-ips'],
    queryFn: () => apiRequest<LockedIpListResponse>('/api/admin/security/locked-ips'),
  });

  // Admin credentials form state
  const [currentPassword, setCurrentPassword] = useState('');
  const [newUsername, setNewUsername] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');

  // Editable global runtime parameters state
  const [steamApiBaseUrl, setSteamApiBaseUrl] = useState('');
  const [steamWebApiKey, setSteamWebApiKey] = useState('');
  const [clearSteamKey, setClearSteamKey] = useState(false);
  const [params, setParams] = useState<NumericParamForm>(emptyNumericParams);

  const setParam = (key: NumericParamKey, value: string) =>
    setParams((prev) => ({ ...prev, [key]: value }));

  const data = settingsQuery.data;
  const overriddenSet = new Set(data?.overridden_keys ?? []);

  useEffect(() => {
    if (!data) return;
    setNewUsername(data.admin_account.username);
    setSteamApiBaseUrl(data.editable.steam_api_base_url);
    setSteamWebApiKey('');
    setClearSteamKey(false);
    setParams(
      Object.fromEntries(
        NUMERIC_PARAM_KEYS.map((k) => [k, String(data.editable[k])]),
      ) as NumericParamForm,
    );
  }, [data]);

  const credentialsMutation = useMutation({
    mutationFn: async () => {
      if (!currentPassword) {
        throw new Error('请输入当前管理员密码');
      }
      const trimmedUser = newUsername.trim();
      const userChanged = Boolean(trimmedUser && trimmedUser !== data?.admin_account.username);
      const pwdChanged = Boolean(newPassword);
      if (!userChanged && !pwdChanged) {
        throw new Error('请修改用户名或输入新密码后再提交');
      }
      if (pwdChanged) {
        if (newPassword.length < 8) {
          throw new Error('新密码长度至少为 8 位');
        }
        if (newPassword !== confirmPassword) {
          throw new Error('两次输入的新密码不一致');
        }
      }
      const payload: AdminCredentialsUpdatePayload = {
        current_password: currentPassword,
      };
      if (userChanged) payload.new_username = trimmedUser;
      if (pwdChanged) payload.new_password = newPassword;

      return apiRequest<AdminCredentialsUpdateResponse>('/api/admin/settings/credentials', {
        method: 'POST',
        body: payload,
      });
    },
    onSuccess: async (resp) => {
      await replaceSessionToken(resp.access_token);
      setCurrentPassword('');
      setNewPassword('');
      setConfirmPassword('');
      queryClient.invalidateQueries({ queryKey: ['system-settings'] });
      toast.success(
        `管理员凭据已更新（用户名：${resp.username}，版本 v${resp.credentials_version}），旧会话已失效`,
      );
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : '更新管理员凭据失败');
    },
  });

  const saveParamsMutation = useMutation({
    mutationFn: async () => {
      const numericPayload = Object.fromEntries(
        NUMERIC_PARAM_KEYS.map((k) => [k, Number(params[k])]),
      ) as Record<NumericParamKey, number>;
      const payload: SystemSettingsUpdatePayload = {
        ...numericPayload,
        steam_api_base_url: steamApiBaseUrl.trim(),
        clear_steam_web_api_key: clearSteamKey,
      };
      if (!clearSteamKey && steamWebApiKey.trim()) {
        payload.steam_web_api_key = steamWebApiKey.trim();
      }

      return apiRequest<SystemSettingsResponse>('/api/admin/settings', {
        method: 'PATCH',
        body: payload,
      });
    },
    onSuccess: () => {
      setSteamWebApiKey('');
      setClearSteamKey(false);
      queryClient.invalidateQueries({ queryKey: ['system-settings'] });
      toast.success('全局运行参数已保存并实时生效');
    },
    onError: (err) => {
      toast.error(err instanceof Error ? err.message : '保存全局参数失败');
    },
  });

  const resetMutation = useMutation({
    mutationFn: () =>
      apiRequest<SystemSettingsResponse>('/api/admin/settings/reset', { method: 'POST' }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['system-settings'] });
      toast.success('已清除数据库参数覆盖并恢复 .env 默认值（管理员账号密码不受影响）');
    },
    onError: (err) => {
      toast.error(err instanceof ApiError ? err.message : '恢复默认配置失败');
    },
  });

  const unlockIpMutation = useMutation({
    mutationFn: (ip: string) =>
      apiRequest(`/api/admin/security/locked-ips${buildQueryString({ ip })}`, {
        method: 'DELETE',
      }),
    onSuccess: (_data, ip) => {
      queryClient.invalidateQueries({ queryKey: ['locked-ips'] });
      toast.success(`已解除 IP ${ip} 的登录锁定`);
    },
    onError: (err) => {
      toast.error(err instanceof ApiError ? err.message : '解除锁定失败');
    },
  });

  const handleSaveCredentials = (e: FormEvent) => {
    e.preventDefault();
    credentialsMutation.mutate();
  };

  const handleSaveParams = (e: FormEvent) => {
    e.preventDefault();
    saveParamsMutation.mutate();
  };

  const handleReset = () => {
    if (
      !window.confirm(
        '确认清除数据库中所有全局运行参数覆盖并恢复为 .env 初始值？（已修改的管理员用户名与密码将保留）',
      )
    ) {
      return;
    }
    resetMutation.mutate();
  };

  const renderFieldLabel = (label: string, settingKey: string) => (
    <div className="flex items-center justify-between gap-1">
      <Label>{label}</Label>
      {overriddenSet.has(settingKey) ? (
        <Badge variant="info" className="px-1.5 py-0 text-[10px]">
          已覆盖
        </Badge>
      ) : null}
    </div>
  );

  if (settingsQuery.isLoading || !data) {
    return (
      <div className="flex items-center justify-center py-20 text-xs text-muted-foreground">
        <Loader2 className="mr-2 h-4 w-4 animate-spin" />
        正在加载系统配置...
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {/* 1. Admin Account & Password */}
      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <CardTitle className="flex items-center gap-2">
                <KeyRound className="h-4 w-4 text-primary" />
                管理员账号与密码
              </CardTitle>
              <CardDescription>
                修改后持久化至数据库（PBKDF2-HMAC-SHA256 哈希存储）并立即同步至 WebUI 与 SQLAdmin；旧令牌与旧后台会话即刻失效
              </CardDescription>
            </div>
            <div className="flex items-center gap-2">
              <Badge variant="outline" className="font-mono-num">
                凭据版本 v{data.admin_account.credentials_version}
              </Badge>
              <Badge variant={data.admin_account.has_password_override ? 'info' : 'secondary'}>
                {data.admin_account.has_password_override ? '数据库密码哈希' : '.env 初始密码'}
              </Badge>
            </div>
          </div>
        </CardHeader>
        <CardContent>
          <form onSubmit={handleSaveCredentials} className="space-y-4">
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-4">
              <div className="space-y-1.5">
                <Label htmlFor="cred-current">当前密码 *</Label>
                <Input
                  id="cred-current"
                  type="password"
                  required
                  autoComplete="current-password"
                  value={currentPassword}
                  onChange={(e) => setCurrentPassword(e.target.value)}
                  placeholder="验证当前管理员密码"
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="cred-user">管理员用户名</Label>
                <Input
                  id="cred-user"
                  value={newUsername}
                  onChange={(e) => setNewUsername(e.target.value)}
                  placeholder="admin"
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="cred-new">新密码（≥ 8 位，留空不改）</Label>
                <Input
                  id="cred-new"
                  type="password"
                  autoComplete="new-password"
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  placeholder="留空保持当前密码"
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="cred-confirm">确认新密码</Label>
                <Input
                  id="cred-confirm"
                  type="password"
                  autoComplete="new-password"
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  placeholder="再次输入新密码"
                />
              </div>
            </div>
            <div className="flex justify-end">
              <Button type="submit" disabled={credentialsMutation.isPending}>
                {credentialsMutation.isPending ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <Shield className="h-4 w-4" />
                )}
                更新管理员凭据
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>

      {/* 2 & 3. Global Runtime Parameters Form */}
      <form onSubmit={handleSaveParams} className="space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <SlidersHorizontal className="h-4 w-4" />
            <span>
              以下全局参数保存在数据库 system_settings 表中，提交后实时生效，重启服务后继续保持
            </span>
            {data.overridden_keys.length > 0 ? (
              <Badge variant="info">当前覆盖 {data.overridden_keys.length} 项</Badge>
            ) : null}
          </div>
          <div className="flex items-center gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={resetMutation.isPending || data.overridden_keys.length === 0}
              onClick={handleReset}
            >
              {resetMutation.isPending ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <RotateCcw className="h-3.5 w-3.5" />
              )}
              恢复 .env 默认参数
            </Button>
            <Button type="submit" size="sm" disabled={saveParamsMutation.isPending}>
              {saveParamsMutation.isPending ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Save className="h-3.5 w-3.5" />
              )}
              保存全局参数
            </Button>
          </div>
        </div>

        {/* Rate Limits, Cooldown, Audit & Token TTL */}
        <Card>
          <CardHeader>
            <CardTitle>全局限流、冷却、抽样审计与 JWT 有效期</CardTitle>
            <CardDescription>
              单玩家默认滑动窗口上限、违规自动冷却阈值、对话审计抽样率以及令牌签发时长
            </CardDescription>
          </CardHeader>
          <CardContent className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <div className="space-y-1.5">
              {renderFieldLabel('默认全局 RPM 上限 (次/分)', 'rate_limit_rpm_default')}
              <Input
                type="number"
                min={1}
                value={params.rate_limit_rpm_default}
                onChange={(e) => setParam('rate_limit_rpm_default', e.target.value)}
                className="font-mono-num"
              />
            </div>
            <div className="space-y-1.5">
              {renderFieldLabel('默认全局 TPM 上限 (Token/分)', 'rate_limit_tpm_default')}
              <Input
                type="number"
                min={100}
                value={params.rate_limit_tpm_default}
                onChange={(e) => setParam('rate_limit_tpm_default', e.target.value)}
                className="font-mono-num"
              />
            </div>
            <div className="space-y-1.5">
              {renderFieldLabel('触发自动冷却违规次数', 'cooldown_strike_threshold')}
              <Input
                type="number"
                min={1}
                value={params.cooldown_strike_threshold}
                onChange={(e) => setParam('cooldown_strike_threshold', e.target.value)}
                className="font-mono-num"
              />
            </div>
            <div className="space-y-1.5">
              {renderFieldLabel('自动冷却持续秒数', 'cooldown_duration_seconds')}
              <Input
                type="number"
                min={10}
                value={params.cooldown_duration_seconds}
                onChange={(e) => setParam('cooldown_duration_seconds', e.target.value)}
                className="font-mono-num"
              />
            </div>
            <div className="space-y-1.5">
              {renderFieldLabel(
                `抽样审计比例 (${(Number(params.audit_sample_rate || 0) * 100).toFixed(1)}%)`,
                'audit_sample_rate',
              )}
              <Input
                type="number"
                step="0.01"
                min={0}
                max={1}
                value={params.audit_sample_rate}
                onChange={(e) => setParam('audit_sample_rate', e.target.value)}
                className="font-mono-num"
              />
            </div>
            <div className="space-y-1.5">
              {renderFieldLabel('玩家 JWT 有效期 (秒)', 'jwt_expire_seconds')}
              <Input
                type="number"
                min={60}
                max={86400}
                value={params.jwt_expire_seconds}
                onChange={(e) => setParam('jwt_expire_seconds', e.target.value)}
                className="font-mono-num"
              />
            </div>
            <div className="space-y-1.5">
              {renderFieldLabel('管理员 JWT 有效期 (秒)', 'admin_jwt_expire_seconds')}
              <Input
                type="number"
                min={60}
                max={86400}
                value={params.admin_jwt_expire_seconds}
                onChange={(e) => setParam('admin_jwt_expire_seconds', e.target.value)}
                className="font-mono-num"
              />
            </div>
            <div className="space-y-1.5">
              {renderFieldLabel(
                `默认上下文最大字节 (${formatMiB(params.default_max_context_bytes)})`,
                'default_max_context_bytes',
              )}
              <Input
                type="number"
                min={1024}
                value={params.default_max_context_bytes}
                onChange={(e) => setParam('default_max_context_bytes', e.target.value)}
                className="font-mono-num"
              />
            </div>
            <div className="space-y-1.5">
              {renderFieldLabel('默认加密上下文最大历史轮数', 'default_max_context_history_turns')}
              <Input
                type="number"
                min={1}
                value={params.default_max_context_history_turns}
                onChange={(e) => setParam('default_max_context_history_turns', e.target.value)}
                className="font-mono-num"
              />
            </div>
          </CardContent>
        </Card>

        {/* IP Brute-Force Lockout & Auth Rate Limit */}
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <ShieldAlert className="h-4 w-4 text-primary" />
              登录防爆破与来源 IP 限流（应用层 Redis 锁定）
            </CardTitle>
            <CardDescription>
              WebUI 登录与 SQLAdmin 登录共用失败计数与锁定状态；达到阈值后直接返回 HTTP 429 与 Retry-After，且对 Cloudflare 隧道与直连流量均生效
            </CardDescription>
          </CardHeader>
          <CardContent className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <div className="space-y-1.5">
              {renderFieldLabel('管理员登录允许失败次数', 'admin_login_max_failures')}
              <Input
                type="number"
                min={1}
                max={100}
                value={params.admin_login_max_failures}
                onChange={(e) => setParam('admin_login_max_failures', e.target.value)}
                className="font-mono-num"
              />
            </div>
            <div className="space-y-1.5">
              {renderFieldLabel('失败统计窗口 (秒)', 'admin_login_fail_window_seconds')}
              <Input
                type="number"
                min={30}
                max={86400}
                value={params.admin_login_fail_window_seconds}
                onChange={(e) => setParam('admin_login_fail_window_seconds', e.target.value)}
                className="font-mono-num"
              />
            </div>
            <div className="space-y-1.5">
              {renderFieldLabel('触发锁定持续时长 (秒)', 'admin_login_lockout_seconds')}
              <Input
                type="number"
                min={30}
                max={86400}
                value={params.admin_login_lockout_seconds}
                onChange={(e) => setParam('admin_login_lockout_seconds', e.target.value)}
                className="font-mono-num"
              />
            </div>
            <div className="space-y-1.5">
              {renderFieldLabel('Steam 换票单 IP RPM 上限', 'auth_ip_rpm_limit')}
              <Input
                type="number"
                min={1}
                max={10000}
                value={params.auth_ip_rpm_limit}
                onChange={(e) => setParam('auth_ip_rpm_limit', e.target.value)}
                className="font-mono-num"
              />
            </div>
          </CardContent>
        </Card>

        {/* Steam Auth & Multimodal Limits */}
        <Card>
          <CardHeader>
            <CardTitle>Steam 鉴权与全局多模态上限</CardTitle>
            <CardDescription>
              Steam Publisher Web API 参数以及图片/音频全局数量与体积上限（允许登录的 AppID 由已启用插件清单自动决定）
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-5">
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              <div className="space-y-1.5">
                {renderFieldLabel('Steam API 基地址', 'steam_api_base_url')}
                <Input
                  value={steamApiBaseUrl}
                  onChange={(e) => setSteamApiBaseUrl(e.target.value)}
                  className="font-mono-num text-xs"
                />
              </div>
              <div className="space-y-1.5">
                {renderFieldLabel('Steam 请求超时 (秒)', 'steam_api_timeout_seconds')}
                <Input
                  type="number"
                  step="0.5"
                  min={0.5}
                  value={params.steam_api_timeout_seconds}
                  onChange={(e) => setParam('steam_api_timeout_seconds', e.target.value)}
                  className="font-mono-num"
                />
              </div>
            </div>

            <div className="grid grid-cols-1 gap-4 md:grid-cols-3 items-end">
              <div className="space-y-1.5 md:col-span-2">
                {renderFieldLabel(
                  `Steam Web API Key (${
                    data.editable.has_steam_web_api_key
                      ? `已配置：${data.editable.steam_web_api_key_masked}`
                      : '未配置'
                  })`,
                  'steam_web_api_key',
                )}
                <Input
                  type="password"
                  disabled={clearSteamKey}
                  value={steamWebApiKey}
                  onChange={(e) => setSteamWebApiKey(e.target.value)}
                  placeholder={
                    data.editable.has_steam_web_api_key
                      ? '留空保持原密钥不变'
                      : '输入 Steam Publisher Web API Key'
                  }
                />
              </div>
              <div className="flex h-9 items-center justify-between rounded-md border border-border px-3">
                <span className="text-xs text-muted-foreground">保存时清空密钥</span>
                <Switch checked={clearSteamKey} onCheckedChange={setClearSteamKey} />
              </div>
            </div>

            <div className="grid grid-cols-1 gap-4 border-t border-border pt-4 sm:grid-cols-2 lg:grid-cols-4">
              <div className="space-y-1.5">
                {renderFieldLabel('单次最大图片数', 'max_images_per_request')}
                <Input
                  type="number"
                  min={1}
                  value={params.max_images_per_request}
                  onChange={(e) => setParam('max_images_per_request', e.target.value)}
                  className="font-mono-num"
                />
              </div>
              <div className="space-y-1.5">
                {renderFieldLabel(
                  `单图最大字节 (${formatMiB(params.max_image_bytes)})`,
                  'max_image_bytes',
                )}
                <Input
                  type="number"
                  min={1024}
                  value={params.max_image_bytes}
                  onChange={(e) => setParam('max_image_bytes', e.target.value)}
                  className="font-mono-num"
                />
              </div>
              <div className="space-y-1.5">
                {renderFieldLabel('单次最大音频数', 'max_audios_per_request')}
                <Input
                  type="number"
                  min={1}
                  value={params.max_audios_per_request}
                  onChange={(e) => setParam('max_audios_per_request', e.target.value)}
                  className="font-mono-num"
                />
              </div>
              <div className="space-y-1.5">
                {renderFieldLabel(
                  `单音频最大字节 (${formatMiB(params.max_audio_bytes)})`,
                  'max_audio_bytes',
                )}
                <Input
                  type="number"
                  min={1024}
                  value={params.max_audio_bytes}
                  onChange={(e) => setParam('max_audio_bytes', e.target.value)}
                  className="font-mono-num"
                />
              </div>
            </div>
          </CardContent>
        </Card>
      </form>

      {/* 4. Active Locked IPs */}
      <Card>
        <CardHeader className="flex flex-row items-center justify-between gap-2">
          <div>
            <CardTitle className="flex items-center gap-2">
              <ShieldAlert className="h-4 w-4 text-destructive" />
              当前锁定 IP 列表 ({lockedIpsQuery.data?.items.length ?? 0})
            </CardTitle>
            <CardDescription>
              展示 Redis 中正处于管理员登录锁定状态的客户端 IP，可手动提前解除锁定
            </CardDescription>
          </div>
          <Button
            variant="outline"
            size="sm"
            onClick={() => lockedIpsQuery.refetch()}
            disabled={lockedIpsQuery.isFetching}
          >
            <RefreshCw className={cn('h-3.5 w-3.5', lockedIpsQuery.isFetching && 'animate-spin')} />
            刷新
          </Button>
        </CardHeader>
        <CardContent>
          {(lockedIpsQuery.data?.items.length ?? 0) === 0 ? (
            <div className="rounded-lg border border-dashed border-border py-6 text-center text-xs text-muted-foreground">
              当前没有被锁定的来源 IP
            </div>
          ) : (
            <div className="overflow-x-auto rounded-lg border border-border">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-border bg-muted/30 text-muted-foreground">
                    <th className="px-4 py-2 font-medium">客户端 IP</th>
                    <th className="px-3 py-2 font-medium">锁定原因</th>
                    <th className="px-3 py-2 text-right font-medium">剩余锁定时间</th>
                    <th className="px-4 py-2 text-right font-medium">操作</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {lockedIpsQuery.data?.items.map((item) => (
                    <tr key={item.ip} className="hover:bg-muted/25">
                      <td className="px-4 py-2.5 font-mono-num font-medium">{item.ip}</td>
                      <td className="px-3 py-2.5 font-mono-num text-muted-foreground">
                        {item.reason}
                      </td>
                      <td className="px-3 py-2.5 text-right font-mono-num">
                        {item.ttl_seconds} 秒
                      </td>
                      <td className="px-4 py-2.5 text-right">
                        <Button
                          variant="outline"
                          size="sm"
                          disabled={unlockIpMutation.isPending}
                          onClick={() => unlockIpMutation.mutate(item.ip)}
                        >
                          <Unlock className="h-3.5 w-3.5" />
                          解封
                        </Button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </CardContent>
      </Card>

      {/* 5. Read-only Startup Environment Info */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Info className="h-4 w-4 text-muted-foreground" />
            只读启动环境信息
          </CardTitle>
          <CardDescription>
            以下基础设施参数在进程启动时绑定，需修改 .env 并重启网关进程生效
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="grid grid-cols-2 gap-3 text-xs sm:grid-cols-3 lg:grid-cols-4">
            <ReadonlyCell label="应用名称" value={data.readonly.app_name} />
            <ReadonlyCell label="运行环境 (APP_ENV)" value={data.readonly.app_env} />
            <ReadonlyCell label="数据库引擎" value={data.readonly.db_dialect} />
            <ReadonlyCell label="Redis 模式" value={data.readonly.redis_mode} />
            <ReadonlyCell label="日志级别" value={data.readonly.log_level} />
            <ReadonlyCell label="Debug 模式" value={data.readonly.debug ? 'true' : 'false'} />
            <ReadonlyCell
              label="Auth Mock"
              value={
                data.readonly.auth_mock_mode
                  ? data.readonly.auth_mock_allowed_steam_ids_count > 0
                    ? `enabled (${data.readonly.auth_mock_allowed_steam_ids_count} 个测试 ID, 仅限 AppID 480)`
                    : 'enabled (不限测试 ID, 仅限 AppID 480)'
                  : 'disabled'
              }
            />
            <ReadonlyCell
              label="LLM Mock"
              value={data.readonly.llm_mock_mode ? 'enabled' : 'disabled'}
            />
            <ReadonlyCell label="插件目录" value={data.readonly.plugins_dir} />
            <ReadonlyCell label="WebUI 挂载路径" value={data.readonly.ui_base_path} />
            <ReadonlyCell label="SQLAdmin 路径" value={data.readonly.sqladmin_base_path} />
            <ReadonlyCell
              label="出站代理"
              value={data.readonly.outbound_proxy_configured ? '已配置' : '未配置'}
            />
            <ReadonlyCell
              label="可信转发代理 IP"
              value={data.readonly.trusted_proxy_ips.join(', ') || '(无)'}
            />
          </div>
        </CardContent>
      </Card>
    </div>
  );
}

function ReadonlyCell({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg border border-border bg-muted/25 px-3 py-2">
      <div className="text-[11px] text-muted-foreground">{label}</div>
      <div className="mt-0.5 truncate font-mono-num font-medium text-foreground" title={value}>
        {value}
      </div>
    </div>
  );
}
