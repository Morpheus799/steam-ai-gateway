import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  Activity,
  CheckCircle2,
  Coins,
  Cpu,
  DollarSign,
  RefreshCw,
  RotateCcw,
  Timer,
  Users,
} from 'lucide-react';
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';

import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { EmptyState } from '@/components/ui/data-helpers';
import { Input, NativeSelect } from '@/components/ui/input';
import { apiRequest, buildQueryString } from '@/lib/api';
import {
  cn,
  formatBucketLabel,
  formatCompact,
  formatInt,
  formatLatency,
  formatPercent,
  formatUsd,
  toNumber,
} from '@/lib/utils';
import type {
  Granularity,
  GroupByField,
  SortByField,
  StatsBreakdownResponse,
  StatsOverviewResponse,
  StatsTimeseriesResponse,
} from '@/types/api';

type TimePreset = '1h' | '24h' | '7d' | '30d' | 'all';
type TrendMetric = 'cost' | 'requests' | 'tokens';

const PRESET_OPTIONS: { value: TimePreset; label: string; defaultGranularity: Granularity }[] = [
  { value: '1h', label: '近 1 小时', defaultGranularity: 'hour' },
  { value: '24h', label: '近 24 小时', defaultGranularity: 'hour' },
  { value: '7d', label: '近 7 天', defaultGranularity: 'day' },
  { value: '30d', label: '近 30 天', defaultGranularity: 'day' },
  { value: 'all', label: '全部时间', defaultGranularity: 'day' },
];

const GROUP_BY_LABELS: Record<GroupByField, string> = {
  plugin_name: '按插件',
  slot_name: '按槽位',
  model_alias: '按模型别名',
  steam_id: '按玩家 SteamID',
  app_id: '按游戏 AppID',
};

const SORT_BY_LABELS: Record<SortByField, string> = {
  cost: '按费用排序',
  requests: '按请求数排序',
  tokens: '按 Token 排序',
};

function computeTimeRange(preset: TimePreset): { start_at?: string; end_at?: string } {
  if (preset === 'all') return {};
  const now = new Date();
  const msMap: Record<Exclude<TimePreset, 'all'>, number> = {
    '1h': 3600 * 1000,
    '24h': 24 * 3600 * 1000,
    '7d': 7 * 24 * 3600 * 1000,
    '30d': 30 * 24 * 3600 * 1000,
  };
  return {
    start_at: new Date(now.getTime() - msMap[preset]).toISOString(),
    end_at: now.toISOString(),
  };
}

export function OverviewPage() {
  const [preset, setPreset] = useState<TimePreset>('7d');
  const [granularity, setGranularity] = useState<Granularity>('day');
  const [appIdInput, setAppIdInput] = useState('');
  const [pluginInput, setPluginInput] = useState('');
  const [slotInput, setSlotInput] = useState('');
  const [modelInput, setModelInput] = useState('');
  const [steamInput, setSteamInput] = useState('');
  const [trendMetric, setTrendMetric] = useState<TrendMetric>('cost');
  const [groupBy, setGroupBy] = useState<GroupByField>('plugin_name');
  const [sortBy, setSortBy] = useState<SortByField>('cost');
  const [refreshTick, setRefreshTick] = useState(0);

  const filterParams = useMemo(() => {
    const range = computeTimeRange(preset);
    const parsedAppId = appIdInput.trim() ? Number(appIdInput.trim()) : undefined;
    return {
      ...range,
      app_id: parsedAppId && Number.isInteger(parsedAppId) && parsedAppId > 0 ? parsedAppId : undefined,
      plugin_name: pluginInput.trim() || undefined,
      slot_name: slotInput.trim() || undefined,
      model_alias: modelInput.trim() || undefined,
      steam_id: steamInput.trim() || undefined,
    };
    // refreshTick recomputes rolling time window on manual refresh
  }, [preset, appIdInput, pluginInput, slotInput, modelInput, steamInput, refreshTick]);

  const overviewQuery = useQuery({
    queryKey: ['stats', 'overview', filterParams],
    queryFn: () =>
      apiRequest<StatsOverviewResponse>(
        `/api/admin/stats/overview${buildQueryString(filterParams)}`,
      ),
  });

  const timeseriesQuery = useQuery({
    queryKey: ['stats', 'timeseries', filterParams, granularity],
    queryFn: () =>
      apiRequest<StatsTimeseriesResponse>(
        `/api/admin/stats/timeseries${buildQueryString({ ...filterParams, granularity })}`,
      ),
  });

  const breakdownQuery = useQuery({
    queryKey: ['stats', 'breakdown', filterParams, groupBy, sortBy],
    queryFn: () =>
      apiRequest<StatsBreakdownResponse>(
        `/api/admin/stats/breakdown${buildQueryString({
          ...filterParams,
          group_by: groupBy,
          sort_by: sortBy,
          limit: 20,
        })}`,
      ),
  });

  const chartSeries = useMemo(
    () =>
      (timeseriesQuery.data?.items ?? []).map((item) => ({
        label: formatBucketLabel(item.bucket, granularity),
        bucket: item.bucket,
        cost: toNumber(item.total_cost_usd),
        success: item.success_requests,
        failed: item.failed_requests,
        promptTokens: item.total_prompt_tokens,
        completionTokens: item.total_completion_tokens,
        avgLatencyMs: item.avg_latency_ms,
      })),
    [timeseriesQuery.data, granularity],
  );

  const breakdownChartData = useMemo(
    () =>
      (breakdownQuery.data?.items ?? []).slice(0, 10).map((item) => ({
        key: item.key,
        value:
          sortBy === 'cost'
            ? toNumber(item.total_cost_usd)
            : sortBy === 'requests'
              ? item.total_requests
              : item.total_tokens,
      })),
    [breakdownQuery.data, sortBy],
  );

  const ov = overviewQuery.data;
  const isFetching =
    overviewQuery.isFetching || timeseriesQuery.isFetching || breakdownQuery.isFetching;

  const handlePresetChange = (next: TimePreset) => {
    setPreset(next);
    const found = PRESET_OPTIONS.find((p) => p.value === next);
    if (found) {
      setGranularity(found.defaultGranularity);
    }
  };

  const resetFilters = () => {
    setPreset('7d');
    setGranularity('day');
    setAppIdInput('');
    setPluginInput('');
    setSlotInput('');
    setModelInput('');
    setSteamInput('');
  };

  return (
    <div className="space-y-5">
      {/* Global Filter Bar */}
      <Card>
        <CardContent className="pt-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="inline-flex flex-wrap items-center rounded-lg border border-border bg-muted/50 p-0.5">
              {PRESET_OPTIONS.map((opt) => (
                <button
                  key={opt.value}
                  type="button"
                  onClick={() => handlePresetChange(opt.value)}
                  className={cn(
                    'rounded-md px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer',
                    preset === opt.value
                      ? 'bg-card text-foreground shadow-2xs'
                      : 'text-muted-foreground hover:text-foreground',
                  )}
                >
                  {opt.label}
                </button>
              ))}
            </div>

            <div className="flex items-center gap-2">
              <div className="inline-flex items-center rounded-lg border border-border bg-muted/50 p-0.5">
                {(['hour', 'day'] as const).map((g) => (
                  <button
                    key={g}
                    type="button"
                    onClick={() => setGranularity(g)}
                    className={cn(
                      'rounded-md px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer',
                      granularity === g
                        ? 'bg-card text-foreground shadow-2xs'
                        : 'text-muted-foreground hover:text-foreground',
                    )}
                  >
                    {g === 'hour' ? '按小时' : '按天'}
                  </button>
                ))}
              </div>
              <Button variant="outline" size="sm" onClick={resetFilters}>
                <RotateCcw className="h-3.5 w-3.5" />
                重置
              </Button>
              <Button
                variant="outline"
                size="sm"
                onClick={() => setRefreshTick((v) => v + 1)}
                disabled={isFetching}
              >
                <RefreshCw className={cn('h-3.5 w-3.5', isFetching && 'animate-spin')} />
                刷新
              </Button>
            </div>
          </div>

          <div className="mt-3 grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-5">
            <Input
              value={appIdInput}
              onChange={(e) => setAppIdInput(e.target.value)}
              placeholder="筛选 AppID (如 480)"
              className="h-8 text-xs font-mono-num"
            />
            <Input
              value={pluginInput}
              onChange={(e) => setPluginInput(e.target.value)}
              placeholder="筛选插件名 (plugin_name)"
              className="h-8 text-xs"
            />
            <Input
              value={slotInput}
              onChange={(e) => setSlotInput(e.target.value)}
              placeholder="筛选槽位名 (slot_name)"
              className="h-8 text-xs"
            />
            <Input
              value={modelInput}
              onChange={(e) => setModelInput(e.target.value)}
              placeholder="筛选模型别名 (model_alias)"
              className="h-8 text-xs"
            />
            <Input
              value={steamInput}
              onChange={(e) => setSteamInput(e.target.value)}
              placeholder="筛选 SteamID"
              className="h-8 text-xs font-mono-num"
            />
          </div>
        </CardContent>
      </Card>

      {/* 6 KPI Cards */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-6">
        <KpiCard
          title="总请求数"
          value={ov ? formatInt(ov.total_requests) : '-'}
          sub={
            ov
              ? `成功 ${formatInt(ov.success_requests)} / 失败 ${formatInt(ov.failed_requests)}`
              : '加载中'
          }
          icon={Activity}
        />
        <KpiCard
          title="调用成功率"
          value={ov ? formatPercent(ov.success_rate) : '-'}
          sub={ov && ov.failed_requests > 0 ? `异常 ${formatInt(ov.failed_requests)} 次` : '无异常调用'}
          icon={CheckCircle2}
        />
        <KpiCard
          title="累计 Token"
          value={ov ? formatCompact(ov.total_tokens) : '-'}
          sub={
            ov
              ? `入 ${formatCompact(ov.total_prompt_tokens)} / 出 ${formatCompact(ov.total_completion_tokens)}`
              : '加载中'
          }
          icon={Cpu}
        />
        <KpiCard
          title="累计美元费用"
          value={ov ? formatUsd(ov.total_cost_usd) : '-'}
          sub="按渠道单价 6 位精度累计"
          icon={DollarSign}
          accent
        />
        <KpiCard
          title="平均延迟 / TTFT"
          value={ov ? formatLatency(ov.avg_latency_ms) : '-'}
          sub={ov ? `平均首字 TTFT: ${formatLatency(ov.avg_ttft_ms)}` : '加载中'}
          icon={Timer}
        />
        <KpiCard
          title="去重活跃玩家"
          value={ov ? formatInt(ov.active_players) : '-'}
          sub="按 (AppID, SteamID) 统计"
          icon={Users}
        />
      </div>

      {/* Trend Chart */}
      <Card>
        <CardHeader className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <CardTitle>时序消耗趋势</CardTitle>
            <CardDescription>
              按{granularity === 'hour' ? '小时' : '天'}聚合展示所选筛选条件下的用量变化
            </CardDescription>
          </div>
          <div className="inline-flex items-center rounded-lg border border-border bg-muted/50 p-0.5">
            {(
              [
                { id: 'cost', label: '美元费用', icon: Coins },
                { id: 'requests', label: '请求数', icon: Activity },
                { id: 'tokens', label: 'Token 消耗', icon: Cpu },
              ] as const
            ).map((tab) => (
              <button
                key={tab.id}
                type="button"
                onClick={() => setTrendMetric(tab.id)}
                className={cn(
                  'rounded-md px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer',
                  trendMetric === tab.id
                    ? 'bg-card text-foreground shadow-2xs'
                    : 'text-muted-foreground hover:text-foreground',
                )}
              >
                {tab.label}
              </button>
            ))}
          </div>
        </CardHeader>
        <CardContent>
          {chartSeries.length === 0 ? (
            <EmptyState
              title="当前筛选条件下暂无时序数据"
              description="调整时间范围或维度筛选后可查看对应消耗曲线"
            />
          ) : (
            <div className="h-[300px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                {trendMetric === 'cost' ? (
                  <AreaChart data={chartSeries} margin={{ top: 8, right: 16, left: 6, bottom: 0 }}>
                    <defs>
                      <linearGradient id="costGradient" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="5%" stopColor="var(--chart-1)" stopOpacity={0.35} />
                        <stop offset="95%" stopColor="var(--chart-1)" stopOpacity={0.02} />
                      </linearGradient>
                    </defs>
                    <CartesianGrid strokeDasharray="3 3" stroke="var(--chart-grid)" vertical={false} />
                    <XAxis
                      dataKey="label"
                      tick={{ fill: 'var(--chart-axis)', fontSize: 11 }}
                      axisLine={false}
                      tickLine={false}
                    />
                    <YAxis
                      tick={{ fill: 'var(--chart-axis)', fontSize: 11 }}
                      axisLine={false}
                      tickLine={false}
                      tickFormatter={(v: number) => `$${v.toFixed(4)}`}
                      width={74}
                    />
                    <Tooltip
                      contentStyle={{
                        backgroundColor: 'var(--popover)',
                        borderColor: 'var(--border)',
                        borderRadius: '8px',
                        fontSize: '12px',
                      }}
                      formatter={(val: number) => [formatUsd(val, 6), '费用 (USD)']}
                    />
                    <Area
                      type="monotone"
                      dataKey="cost"
                      stroke="var(--chart-1)"
                      strokeWidth={2}
                      fill="url(#costGradient)"
                    />
                  </AreaChart>
                ) : trendMetric === 'requests' ? (
                  <BarChart data={chartSeries} margin={{ top: 8, right: 16, left: 6, bottom: 0 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="var(--chart-grid)" vertical={false} />
                    <XAxis
                      dataKey="label"
                      tick={{ fill: 'var(--chart-axis)', fontSize: 11 }}
                      axisLine={false}
                      tickLine={false}
                    />
                    <YAxis
                      tick={{ fill: 'var(--chart-axis)', fontSize: 11 }}
                      axisLine={false}
                      tickLine={false}
                    />
                    <Tooltip
                      contentStyle={{
                        backgroundColor: 'var(--popover)',
                        borderColor: 'var(--border)',
                        borderRadius: '8px',
                        fontSize: '12px',
                      }}
                    />
                    <Bar dataKey="success" name="成功请求" stackId="req" fill="var(--chart-2)" radius={[0, 0, 0, 0]} />
                    <Bar dataKey="failed" name="失败/取消" stackId="req" fill="var(--chart-4)" radius={[4, 4, 0, 0]} />
                  </BarChart>
                ) : (
                  <BarChart data={chartSeries} margin={{ top: 8, right: 16, left: 6, bottom: 0 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="var(--chart-grid)" vertical={false} />
                    <XAxis
                      dataKey="label"
                      tick={{ fill: 'var(--chart-axis)', fontSize: 11 }}
                      axisLine={false}
                      tickLine={false}
                    />
                    <YAxis
                      tick={{ fill: 'var(--chart-axis)', fontSize: 11 }}
                      axisLine={false}
                      tickLine={false}
                      tickFormatter={(v: number) => formatCompact(v)}
                    />
                    <Tooltip
                      contentStyle={{
                        backgroundColor: 'var(--popover)',
                        borderColor: 'var(--border)',
                        borderRadius: '8px',
                        fontSize: '12px',
                      }}
                      formatter={(val: number, name: string) => [formatInt(val), name]}
                    />
                    <Bar dataKey="promptTokens" name="输入 Token" stackId="tok" fill="var(--chart-1)" />
                    <Bar dataKey="completionTokens" name="输出 Token" stackId="tok" fill="var(--chart-5)" radius={[4, 4, 0, 0]} />
                  </BarChart>
                )}
              </ResponsiveContainer>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Multi-dimension Breakdown */}
      <Card>
        <CardHeader className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <CardTitle>多维分组排行（Top 20）</CardTitle>
            <CardDescription>按游戏、插件、槽位、模型别名或玩家维度汇总消耗明细</CardDescription>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <NativeSelect
              value={groupBy}
              onChange={(e) => setGroupBy(e.target.value as GroupByField)}
              className="h-8 w-36 text-xs"
            >
              {(Object.keys(GROUP_BY_LABELS) as GroupByField[]).map((k) => (
                <option key={k} value={k}>
                  {GROUP_BY_LABELS[k]}
                </option>
              ))}
            </NativeSelect>
            <NativeSelect
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value as SortByField)}
              className="h-8 w-32 text-xs"
            >
              {(Object.keys(SORT_BY_LABELS) as SortByField[]).map((k) => (
                <option key={k} value={k}>
                  {SORT_BY_LABELS[k]}
                </option>
              ))}
            </NativeSelect>
          </div>
        </CardHeader>
        <CardContent>
          {(breakdownQuery.data?.items.length ?? 0) === 0 ? (
            <EmptyState title="暂无分组排行数据" />
          ) : (
            <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
              <div className="h-[320px] xl:col-span-5">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart
                    data={breakdownChartData}
                    layout="vertical"
                    margin={{ top: 4, right: 20, left: 8, bottom: 4 }}
                  >
                    <CartesianGrid strokeDasharray="3 3" stroke="var(--chart-grid)" horizontal={false} />
                    <XAxis
                      type="number"
                      tick={{ fill: 'var(--chart-axis)', fontSize: 11 }}
                      axisLine={false}
                      tickLine={false}
                      tickFormatter={(v: number) =>
                        sortBy === 'cost' ? `$${v.toFixed(4)}` : formatCompact(v)
                      }
                    />
                    <YAxis
                      type="category"
                      dataKey="key"
                      width={110}
                      tick={{ fill: 'var(--chart-axis)', fontSize: 11 }}
                      axisLine={false}
                      tickLine={false}
                    />
                    <Tooltip
                      contentStyle={{
                        backgroundColor: 'var(--popover)',
                        borderColor: 'var(--border)',
                        borderRadius: '8px',
                        fontSize: '12px',
                      }}
                      formatter={(val: number) => [
                        sortBy === 'cost' ? formatUsd(val, 6) : formatInt(val),
                        SORT_BY_LABELS[sortBy],
                      ]}
                    />
                    <Bar dataKey="value" fill="var(--chart-1)" radius={[0, 4, 4, 0]} maxBarSize={24} />
                  </BarChart>
                </ResponsiveContainer>
              </div>

              <div className="overflow-x-auto xl:col-span-7">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-border text-muted-foreground">
                      <th className="py-2 pr-3 font-medium">维度键</th>
                      <th className="py-2 px-3 text-right font-medium">请求数</th>
                      <th className="py-2 px-3 text-right font-medium">成功率</th>
                      <th className="py-2 px-3 text-right font-medium">总 Token</th>
                      <th className="py-2 px-3 text-right font-medium">美元费用</th>
                      <th className="py-2 pl-3 text-right font-medium">平均延迟</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {breakdownQuery.data?.items.map((row) => (
                      <tr key={row.key} className="hover:bg-muted/40">
                        <td className="py-2.5 pr-3 font-medium font-mono-num">{row.key}</td>
                        <td className="py-2.5 px-3 text-right font-mono-num">
                          {formatInt(row.total_requests)}
                        </td>
                        <td className="py-2.5 px-3 text-right font-mono-num">
                          {formatPercent(row.success_rate)}
                        </td>
                        <td className="py-2.5 px-3 text-right font-mono-num">
                          {formatInt(row.total_tokens)}
                        </td>
                        <td className="py-2.5 px-3 text-right font-mono-num text-primary">
                          {formatUsd(row.total_cost_usd)}
                        </td>
                        <td className="py-2.5 pl-3 text-right font-mono-num text-muted-foreground">
                          {formatLatency(row.avg_latency_ms)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

function KpiCard({
  title,
  value,
  sub,
  icon: Icon,
  accent = false,
}: {
  title: string;
  value: string;
  sub: string;
  icon: typeof Activity;
  accent?: boolean;
}) {
  return (
    <Card>
      <CardContent className="p-4">
        <div className="flex items-center justify-between text-xs text-muted-foreground">
          <span>{title}</span>
          <Icon className="h-3.5 w-3.5 opacity-75" />
        </div>
        <div
          className={cn(
            'mt-2 truncate text-xl font-semibold tracking-tight font-mono-num',
            accent && 'text-primary',
          )}
        >
          {value}
        </div>
        <div className="mt-1 truncate text-[11px] text-muted-foreground">{sub}</div>
      </CardContent>
    </Card>
  );
}
