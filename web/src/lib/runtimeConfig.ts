declare global {
  interface Window {
    __GATEWAY_CONFIG__?: {
      uiBasePath?: string;
      sqladminBasePath?: string;
    };
  }
}

function normalizePath(raw: string | undefined, fallback: string): string {
  const cleaned = (raw ?? '').trim().replace(/\/+$/, '');
  return cleaned || fallback;
}

export const UI_BASE_PATH = normalizePath(window.__GATEWAY_CONFIG__?.uiBasePath, '/ui');
export const SQLADMIN_BASE_PATH = normalizePath(
  window.__GATEWAY_CONFIG__?.sqladminBasePath,
  '/admin',
);
