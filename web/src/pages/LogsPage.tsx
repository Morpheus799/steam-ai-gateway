import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Copy, ExternalLink, RefreshCw, RotateCcw, Search } from 'lucide-react';
import { toast } from 'sonner';

import { StatusBadge } from '@/components/StatusBadges';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { EmptyState, PaginationBar } from '@/components/ui/data-helpers';
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input, NativeSelect } from '@/components/ui/input';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { apiRequest, buildQueryString } from '@/lib/api';
import { cn, formatDateTime, formatInt, formatLatency, formatUsd } from '@/lib/utils';
import type {
  AuditLogItem,
  PaginatedResponse,
  RequestTraceResponse,
  UsageLogItem,
} from '@/types/api';

export function LogsPage() {
  const [activeTab, setActiveTab] = useState<'usage' | 'audit'>('usage');

  // Usage filters
  const [uReqId, setUReqId] = useState('');
  const [uAppId, setUAppId] = useState('');
  const [uSteamId, setUSteamId] = useState('');
  const [uPlugin, setUPlugin] = useState('');
  const [uSlot, setUSlot] = useState('');
  const [uModel, setUModel] = useState('');
  const [uStatus, setUStatus] = useState('');
  const [uPage, setUPage] = useState(1);

  // Audit filters
  const [aReqId, setAReqId] = useState('');
  const [aAppId, setAAppId] = useState('');
  const [aSteamId, setASteamId] = useState('');
  const [aPlugin, setAPlugin] = useState('');
  const [aEvent, setAEvent] = useState('');
  const [aPage, setAPage] = useState(1);

  // Drawer states
  const [traceRequestId, setTraceRequestId] = useState<string | null>(null);
  const [selectedAudit, setSelectedAudit] = useState<AuditLogItem | null>(null);

  const usageParams = useMemo(() => {
    const parsedApp = uAppId.trim() ? Number(uAppId.trim()) : undefined;
    return {
      request_id: uReqId.trim() || undefined,
      app_id: parsedApp && Number.isInteger(parsedApp) && parsedApp > 0 ? parsedApp : undefined,
      steam_id: uSteamId.trim() || undefined,
      plugin_name: uPlugin.trim() || undefined,
      slot_name: uSlot.trim() || undefined,
      model_alias: uModel.trim() || undefined,
      status: uStatus || undefined,
      page: uPage,
      page_size: 25,
    };
  }, [uReqId, uAppId, uSteamId, uPlugin, uSlot, uModel, uStatus, uPage]);

  const auditParams = useMemo(() => {
    const parsedApp = aAppId.trim() ? Number(aAppId.trim()) : undefined;
    return {
      request_id: aReqId.trim() || undefined,
      app_id: parsedApp && Number.isInteger(parsedApp) && parsedApp > 0 ? parsedApp : undefined,
      steam_id: aSteamId.trim() || undefined,
      plugin_name: aPlugin.trim() || undefined,
      event_type: aEvent.trim() || undefined,
      page: aPage,
      page_size: 25,
    };
  }, [aReqId, aAppId, aSteamId, aPlugin, aEvent, aPage]);

  const usageQuery = useQuery({
    queryKey: ['logs', 'usage', usageParams],
    queryFn: () =>
      apiRequest<PaginatedResponse<UsageLogItem>>(
        `/api/admin/logs/usage${buildQueryString(usageParams)}`,
      ),
  });

  const auditQuery = useQuery({
    queryKey: ['logs', 'audit', auditParams],
    queryFn: () =>
      apiRequest<PaginatedResponse<AuditLogItem>>(
        `/api/admin/logs/audit${buildQueryString(auditParams)}`,
      ),
  });

  const traceQuery = useQuery({
    queryKey: ['logs', 'trace', traceRequestId],
    enabled: Boolean(traceRequestId),
    queryFn: () =>
      apiRequest<RequestTraceResponse>(
        `/api/admin/logs/usage/by-request/${encodeURIComponent(traceRequestId!)}`,
      ),
  });

  const copyText = (value: string) => {
    navigator.clipboard?.writeText(value);
    toast.success('已复制至剪贴板');
  };

  const resetUsageFilters = () => {
    setUReqId('');
    setUAppId('');
    setUSteamId('');
    setUPlugin('');
    setUSlot('');
    setUModel('');
    setUStatus('');
    setUPage(1);
  };

  const resetAuditFilters = () => {
    setAReqId('');
    setAAppId('');
    setASteamId('');
    setAPlugin('');
    setAEvent('');
    setAPage(1);
  };

  return (
    <div className="space-y-5">
      <Tabs value={activeTab} onValueChange={(v) => setActiveTab(v as 'usage' | 'audit')}>
        <TabsList>
          <TabsTrigger value="usage">
            调用指标明细 ({usageQuery.data?.total ?? 0})
          </TabsTrigger>
          <TabsTrigger value="audit">
            抽样审计原文 ({auditQuery.data?.total ?? 0})
          </TabsTrigger>
        </TabsList>

        {/* Usage Logs Tab */}
        <TabsContent value="usage" className="space-y-4">
          <Card>
            <CardContent className="space-y-3 pt-4">
              <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4 lg:grid-cols-7">
                <div className="relative col-span-2 sm:col-span-1">
                  <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-muted-foreground" />
                  <Input
                    value={uReqId}
                    onChange={(e) => {
                      setUReqId(e.target.value);
                      setUPage(1);
                    }}
                    placeholder="request_id"
                    className="h-8 pl-8 text-xs font-mono-num"
                  />
                </div>
                <Input
                  value={uAppId}
                  onChange={(e) => {
                    setUAppId(e.target.value);
                    setUPage(1);
                  }}
                  placeholder="AppID"
                  className="h-8 text-xs font-mono-num"
                />
                <Input
                  value={uSteamId}
                  onChange={(e) => {
                    setUSteamId(e.target.value);
                    setUPage(1);
                  }}
                  placeholder="SteamID"
                  className="h-8 text-xs font-mono-num"
                />
                <Input
                  value={uPlugin}
                  onChange={(e) => {
                    setUPlugin(e.target.value);
                    setUPage(1);
                  }}
                  placeholder="插件名"
                  className="h-8 text-xs"
                />
                <Input
                  value={uSlot}
                  onChange={(e) => {
                    setUSlot(e.target.value);
                    setUPage(1);
                  }}
                  placeholder="槽位名"
                  className="h-8 text-xs"
                />
                <Input
                  value={uModel}
                  onChange={(e) => {
                    setUModel(e.target.value);
                    setUPage(1);
                  }}
                  placeholder="模型别名"
                  className="h-8 text-xs"
                />
                <NativeSelect
                  value={uStatus}
                  onChange={(e) => {
                    setUStatus(e.target.value);
                    setUPage(1);
                  }}
                  className="h-8 text-xs"
                >
                  <option value="">全部状态</option>
                  <option value="success">success</option>
                  <option value="upstream_error">upstream_error</option>
                  <option value="client_cancelled">client_cancelled</option>
                </NativeSelect>
              </div>
              <div className="flex items-center justify-between text-xs text-muted-foreground">
                <span>点击任意调用记录行可展开同一 request_id 的完整多槽位调用链路</span>
                <div className="flex items-center gap-2">
                  <Button variant="outline" size="sm" onClick={resetUsageFilters}>
                    <RotateCcw className="h-3.5 w-3.5" />
                    重置
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => usageQuery.refetch()}
                    disabled={usageQuery.isFetching}
                  >
                    <RefreshCw className={cn('h-3.5 w-3.5', usageQuery.isFetching && 'animate-spin')} />
                    刷新
                  </Button>
                </div>
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardContent className="p-0">
              {(usageQuery.data?.items.length ?? 0) === 0 ? (
                <EmptyState title="暂无调用日志记录" className="border-0 rounded-none" />
              ) : (
                <>
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-xs">
                      <thead>
                        <tr className="border-b border-border bg-muted/30 text-muted-foreground">
                          <th className="px-4 py-2.5 font-medium">时间</th>
                          <th className="px-3 py-2.5 font-medium">Request ID</th>
                          <th className="px-3 py-2.5 font-medium">玩家 (App / Steam)</th>
                          <th className="px-3 py-2.5 font-medium">插件 / 槽位</th>
                          <th className="px-3 py-2.5 font-medium">模型 / 命中渠道</th>
                          <th className="px-3 py-2.5 font-medium">状态</th>
                          <th className="px-3 py-2.5 text-right font-medium">Token (入/出)</th>
                          <th className="px-3 py-2.5 text-right font-medium">费用</th>
                          <th className="px-4 py-2.5 text-right font-medium">延迟 / TTFT</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-border">
                        {usageQuery.data?.items.map((row) => (
                          <tr
                            key={row.id}
                            onClick={() => setTraceRequestId(row.request_id)}
                            className="cursor-pointer transition-colors hover:bg-accent/50"
                          >
                            <td className="px-4 py-2.5 whitespace-nowrap font-mono-num text-muted-foreground">
                              {formatDateTime(row.created_at)}
                            </td>
                            <td className="px-3 py-2.5 font-mono-num text-primary">
                              {row.request_id.slice(0, 12)}
                            </td>
                            <td className="px-3 py-2.5 font-mono-num">
                              <div>{row.steam_id}</div>
                              <div className="text-[11px] text-muted-foreground">
                                AppID {row.app_id}
                              </div>
                            </td>
                            <td className="px-3 py-2.5">
                              <div className="font-medium">{row.plugin_name}</div>
                              <div className="text-[11px] text-muted-foreground font-mono-num">
                                {row.slot_name}
                              </div>
                            </td>
                            <td className="px-3 py-2.5 font-mono-num">
                              <div>{row.model_alias}</div>
                              <div className="text-[11px] text-muted-foreground">
                                {row.channel_name ?? '-'}
                              </div>
                            </td>
                            <td className="px-3 py-2.5">
                              <StatusBadge status={row.status} />
                            </td>
                            <td className="px-3 py-2.5 text-right font-mono-num">
                              {formatInt(row.prompt_tokens)} / {formatInt(row.completion_tokens)}
                            </td>
                            <td className="px-3 py-2.5 text-right font-mono-num text-primary">
                              {formatUsd(row.cost_usd)}
                            </td>
                            <td className="px-4 py-2.5 text-right font-mono-num text-muted-foreground">
                              <div>{formatLatency(row.latency_ms)}</div>
                              <div className="text-[11px]">
                                TTFT {formatLatency(row.ttft_ms)}
                              </div>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  <PaginationBar
                    page={usageQuery.data!.page}
                    pageSize={usageQuery.data!.page_size}
                    total={usageQuery.data!.total}
                    onPageChange={setUPage}
                  />
                </>
              )}
            </CardContent>
          </Card>
        </TabsContent>

        {/* Audit Logs Tab */}
        <TabsContent value="audit" className="space-y-4">
          <Card>
            <CardContent className="flex flex-wrap items-center justify-between gap-3 pt-4">
              <div className="flex flex-wrap items-center gap-2">
                <Input
                  value={aReqId}
                  onChange={(e) => {
                    setAReqId(e.target.value);
                    setAPage(1);
                  }}
                  placeholder="request_id"
                  className="h-8 w-40 text-xs font-mono-num"
                />
                <Input
                  value={aAppId}
                  onChange={(e) => {
                    setAAppId(e.target.value);
                    setAPage(1);
                  }}
                  placeholder="AppID"
                  className="h-8 w-24 text-xs font-mono-num"
                />
                <Input
                  value={aSteamId}
                  onChange={(e) => {
                    setASteamId(e.target.value);
                    setAPage(1);
                  }}
                  placeholder="SteamID"
                  className="h-8 w-40 text-xs font-mono-num"
                />
                <Input
                  value={aPlugin}
                  onChange={(e) => {
                    setAPlugin(e.target.value);
                    setAPage(1);
                  }}
                  placeholder="插件名"
                  className="h-8 w-32 text-xs"
                />
                <Input
                  value={aEvent}
                  onChange={(e) => {
                    setAEvent(e.target.value);
                    setAPage(1);
                  }}
                  placeholder="事件类型 (如 sample_pass)"
                  className="h-8 w-44 text-xs"
                />
              </div>
              <div className="flex items-center gap-2">
                <Button variant="outline" size="sm" onClick={resetAuditFilters}>
                  <RotateCcw className="h-3.5 w-3.5" />
                  重置
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => auditQuery.refetch()}
                  disabled={auditQuery.isFetching}
                >
                  <RefreshCw className={cn('h-3.5 w-3.5', auditQuery.isFetching && 'animate-spin')} />
                  刷新
                </Button>
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardContent className="p-0">
              {(auditQuery.data?.items.length ?? 0) === 0 ? (
                <EmptyState
                  title="暂无抽样审计日志"
                  description="仅当 AUDIT_SAMPLE_RATE > 0 且命中采样时记录脱敏摘要原文"
                  className="border-0 rounded-none"
                />
              ) : (
                <>
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-xs">
                      <thead>
                        <tr className="border-b border-border bg-muted/30 text-muted-foreground">
                          <th className="px-4 py-2.5 font-medium">时间</th>
                          <th className="px-3 py-2.5 font-medium">Request ID</th>
                          <th className="px-3 py-2.5 font-medium">玩家 / 插件</th>
                          <th className="px-3 py-2.5 font-medium">事件类型</th>
                          <th className="px-3 py-2.5 font-medium">玩家输入预览</th>
                          <th className="px-4 py-2.5 font-medium">模型输出预览</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-border">
                        {auditQuery.data?.items.map((row) => (
                          <tr
                            key={row.id}
                            onClick={() => setSelectedAudit(row)}
                            className="cursor-pointer transition-colors hover:bg-accent/50"
                          >
                            <td className="px-4 py-2.5 whitespace-nowrap font-mono-num text-muted-foreground">
                              {formatDateTime(row.created_at)}
                            </td>
                            <td className="px-3 py-2.5 font-mono-num text-primary">
                              {row.request_id.slice(0, 12)}
                            </td>
                            <td className="px-3 py-2.5">
                              <div className="font-mono-num">{row.steam_id}</div>
                              <div className="text-[11px] text-muted-foreground">
                                AppID {row.app_id} · {row.plugin_name}
                              </div>
                            </td>
                            <td className="px-3 py-2.5">
                              <Badge variant="info">{row.event_type}</Badge>
                            </td>
                            <td className="px-3 py-2.5 max-w-[260px] truncate text-muted-foreground">
                              {row.player_input ?? '-'}
                            </td>
                            <td className="px-4 py-2.5 max-w-[260px] truncate text-muted-foreground">
                              {row.model_output ?? '-'}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  <PaginationBar
                    page={auditQuery.data!.page}
                    pageSize={auditQuery.data!.page_size}
                    total={auditQuery.data!.total}
                    onPageChange={setAPage}
                  />
                </>
              )}
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>

      {/* Request Trace Drawer (Multi-Slot Sequence + Associated Audit) */}
      <Dialog
        open={traceRequestId !== null}
        onOpenChange={(open) => !open && setTraceRequestId(null)}
      >
        <DialogContent mode="drawer" className="max-w-2xl">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <span>请求调用链路详情</span>
              {traceRequestId ? (
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => copyText(traceRequestId)}
                  className="h-6 px-2 font-mono-num text-xs"
                >
                  <Copy className="h-3 w-3" />
                  {traceRequestId}
                </Button>
              ) : null}
            </DialogTitle>
            <DialogDescription>
              按发生时间顺序列出同一次玩家请求触发的全部 LLM 槽位调用及关联抽样审计
            </DialogDescription>
          </DialogHeader>
          <DialogBody className="space-y-4">
            {traceQuery.isLoading ? (
              <p className="text-xs text-muted-foreground">正在加载链路明细...</p>
            ) : (
              <>
                <div className="space-y-2.5">
                  <h4 className="text-xs font-semibold text-muted-foreground">
                    槽位调用序列 ({traceQuery.data?.usage_logs.length ?? 0})
                  </h4>
                  {(traceQuery.data?.usage_logs ?? []).map((item, idx) => (
                    <div
                      key={item.id}
                      className="rounded-lg border border-border bg-muted/25 p-3.5 text-xs space-y-2"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <Badge variant="default" className="font-mono-num">
                            #{idx + 1}
                          </Badge>
                          <span className="font-semibold">{item.plugin_name}</span>
                          <span className="text-muted-foreground">/</span>
                          <span className="font-mono-num font-medium">{item.slot_name}</span>
                          <StatusBadge status={item.status} />
                        </div>
                        <span className="font-mono-num text-muted-foreground">
                          {formatDateTime(item.created_at)}
                        </span>
                      </div>
                      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 font-mono-num">
                        <div>
                          <div className="text-[11px] text-muted-foreground">模型别名</div>
                          <div>{item.model_alias}</div>
                        </div>
                        <div>
                          <div className="text-[11px] text-muted-foreground">命中渠道</div>
                          <div>{item.channel_name ?? '-'}</div>
                        </div>
                        <div>
                          <div className="text-[11px] text-muted-foreground">Token (入/出)</div>
                          <div>
                            {formatInt(item.prompt_tokens)} / {formatInt(item.completion_tokens)}
                          </div>
                        </div>
                        <div>
                          <div className="text-[11px] text-muted-foreground">费用 / 延迟</div>
                          <div className="text-primary">
                            {formatUsd(item.cost_usd)} · {formatLatency(item.latency_ms)}
                          </div>
                        </div>
                      </div>
                    </div>
                  ))}
                </div>

                {(traceQuery.data?.audit_logs.length ?? 0) > 0 ? (
                  <div className="space-y-2.5 border-t border-border pt-4">
                    <h4 className="text-xs font-semibold text-muted-foreground">
                      关联抽样审计 ({traceQuery.data!.audit_logs.length})
                    </h4>
                    {traceQuery.data!.audit_logs.map((a) => (
                      <AuditContentBlock key={a.id} audit={a} />
                    ))}
                  </div>
                ) : null}
              </>
            )}
          </DialogBody>
        </DialogContent>
      </Dialog>

      {/* Audit Detail Drawer */}
      <Dialog
        open={selectedAudit !== null}
        onOpenChange={(open) => !open && setSelectedAudit(null)}
      >
        <DialogContent mode="drawer" className="max-w-2xl">
          {selectedAudit ? (
            <>
              <DialogHeader>
                <DialogTitle className="flex items-center gap-2">
                  <span>抽样审计原文</span>
                  <Badge variant="info">{selectedAudit.event_type}</Badge>
                </DialogTitle>
                <DialogDescription className="flex flex-wrap items-center gap-2 font-mono-num">
                  <span>{selectedAudit.request_id}</span>
                  <Button
                    variant="ghost"
                    size="sm"
                    className="h-6 px-2 text-xs"
                    onClick={() => copyText(selectedAudit.request_id)}
                  >
                    <Copy className="h-3 w-3" />
                    复制
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    className="h-6 px-2 text-xs"
                    onClick={() => {
                      const rid = selectedAudit.request_id;
                      setSelectedAudit(null);
                      setTraceRequestId(rid);
                    }}
                  >
                    <ExternalLink className="h-3 w-3" />
                    查看关联调用指标
                  </Button>
                </DialogDescription>
              </DialogHeader>
              <DialogBody>
                <AuditContentBlock audit={selectedAudit} />
              </DialogBody>
            </>
          ) : null}
        </DialogContent>
      </Dialog>
    </div>
  );
}

function AuditContentBlock({ audit }: { audit: AuditLogItem }) {
  return (
    <div className="space-y-3 text-xs">
      <div className="grid grid-cols-2 gap-2 rounded-lg border border-border bg-muted/30 p-3 font-mono-num sm:grid-cols-4">
        <div>
          <div className="text-[11px] text-muted-foreground">AppID</div>
          <div>{audit.app_id}</div>
        </div>
        <div>
          <div className="text-[11px] text-muted-foreground">SteamID</div>
          <div className="truncate">{audit.steam_id}</div>
        </div>
        <div>
          <div className="text-[11px] text-muted-foreground">插件</div>
          <div>{audit.plugin_name}</div>
        </div>
        <div>
          <div className="text-[11px] text-muted-foreground">记录时间</div>
          <div>{formatDateTime(audit.created_at)}</div>
        </div>
      </div>

      <div className="space-y-1.5">
        <div className="font-medium text-muted-foreground">玩家输入 (player_input)</div>
        <pre className="max-h-72 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-border bg-background p-3 font-mono-num text-xs leading-relaxed">
          {audit.player_input ?? '(空)'}
        </pre>
      </div>

      <div className="space-y-1.5">
        <div className="font-medium text-muted-foreground">模型输出 (model_output)</div>
        <pre className="max-h-80 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-border bg-background p-3 font-mono-num text-xs leading-relaxed">
          {audit.model_output ?? '(空)'}
        </pre>
      </div>
    </div>
  );
}
