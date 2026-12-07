import { useEffect, useState } from 'react';
import { Puzzle } from 'lucide-react';

import { apiFetchBlob } from '@/lib/api';
import { cn } from '@/lib/utils';

const blobUrlCache = new Map<string, string>();

export function PluginIcon({
  pluginName,
  hasIcon,
  iconEtag,
  size = 36,
  className,
}: {
  pluginName: string;
  hasIcon: boolean;
  iconEtag?: string | null;
  size?: number;
  className?: string;
}) {
  const cacheKey = `${pluginName}:${iconEtag ?? 'none'}`;
  const [src, setSrc] = useState<string | null>(() =>
    hasIcon ? (blobUrlCache.get(cacheKey) ?? null) : null,
  );

  useEffect(() => {
    if (!hasIcon) {
      setSrc(null);
      return;
    }
    const cached = blobUrlCache.get(cacheKey);
    if (cached) {
      setSrc(cached);
      return;
    }
    const controller = new AbortController();
    apiFetchBlob(
      `/api/admin/plugins/${encodeURIComponent(pluginName)}/icon`,
      controller.signal,
    )
      .then((blob) => {
        if (!blob || controller.signal.aborted) return;
        const url = URL.createObjectURL(blob);
        blobUrlCache.set(cacheKey, url);
        setSrc(url);
      })
      .catch(() => {
        // fallback to letter badge
      });
    return () => {
      controller.abort();
    };
  }, [cacheKey, hasIcon, pluginName]);

  if (src) {
    return (
      <img
        src={src}
        alt={pluginName}
        width={size}
        height={size}
        style={{ width: size, height: size }}
        className={cn(
          'shrink-0 rounded-lg border border-border bg-muted/40 object-contain p-1',
          className,
        )}
      />
    );
  }

  return (
    <div
      style={{ width: size, height: size }}
      className={cn(
        'flex shrink-0 items-center justify-center rounded-lg border border-border bg-accent text-accent-foreground',
        className,
      )}
    >
      <Puzzle className="h-4 w-4" />
    </div>
  );
}
