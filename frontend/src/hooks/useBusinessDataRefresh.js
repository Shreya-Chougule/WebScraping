import { useEffect } from 'react';

/** Refresh a mounted page after the assistant confirms a persisted mutation. */
export default function useBusinessDataRefresh(refresh, moduleNames) {
  const modulesKey = Array.isArray(moduleNames) ? moduleNames.join('|') : String(moduleNames || '');
  useEffect(() => {
    const accepted = new Set(modulesKey.split('|').filter(Boolean));
    const handleRefresh = (event) => {
      const changed = Array.isArray(event?.detail?.modules) ? event.detail.modules : [];
      if (changed.some((module) => accepted.has(module) || module === '*')) {
        Promise.resolve(refresh()).catch(() => {});
      }
    };
    window.addEventListener('scrapescout:business-data-updated', handleRefresh);
    return () => window.removeEventListener('scrapescout:business-data-updated', handleRefresh);
  }, [refresh, modulesKey]);
}
