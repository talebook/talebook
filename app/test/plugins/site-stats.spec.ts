// @vitest-environment happy-dom
import { flushPromises } from '@vue/test-utils';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('nuxt/app', () => ({
    defineNuxtPlugin: (plugin: unknown) => plugin,
}));

import siteStatsPlugin from '@/plugins/site-stats.client';

interface PluginShape {
    setup: (nuxtApp: { $backend: (url: string, options?: unknown) => Promise<unknown> }) => unknown;
}

function createBackend() {
    return vi.fn(async () => ({ err: 'ok', enabled: true, code: '<script>window.__stats = 1;</script>' }));
}

describe('site-stats client plugin', () => {
    beforeEach(() => {
        document.body.innerHTML = '';
    });

    afterEach(() => {
        document.body.innerHTML = '';
    });

    it('loads the public config and injects the scripts once on setup', async () => {
        const backend = createBackend();
        const plugin = siteStatsPlugin as unknown as PluginShape;
        plugin.setup({ $backend: backend });
        await flushPromises();

        expect(backend).toHaveBeenCalledWith('/site_stats', { silent: true });
        expect(document.body.querySelectorAll('script')).toHaveLength(1);
        expect(document.body.querySelector('script')?.textContent).toBe('window.__stats = 1;');
    });

    it('replaces scripts on refresh and removes them when disabled', async () => {
        const backend = createBackend();
        const plugin = siteStatsPlugin as unknown as PluginShape;
        plugin.setup({ $backend: backend });
        await flushPromises();
        expect(document.body.querySelectorAll('script')).toHaveLength(1);

        backend.mockResolvedValueOnce({ err: 'ok', enabled: true, code: '<script>window.__stats = 2;</script>' });
        window.dispatchEvent(new Event('talebook:site-stats-refresh'));
        await flushPromises();
        let scripts = document.body.querySelectorAll('script');
        expect(scripts).toHaveLength(1);
        expect(scripts[0].textContent).toBe('window.__stats = 2;');

        backend.mockResolvedValueOnce({ err: 'ok', enabled: false, code: '' });
        window.dispatchEvent(new Event('talebook:site-stats-refresh'));
        await flushPromises();
        scripts = document.body.querySelectorAll('script');
        expect(scripts).toHaveLength(0);
    });

    it('does not inject when the public config request fails', async () => {
        const backend = vi.fn(async () => {
            throw new Error('network unavailable');
        });
        const plugin = siteStatsPlugin as unknown as PluginShape;
        plugin.setup({ $backend: backend });
        await flushPromises();
        expect(document.body.querySelectorAll('script')).toHaveLength(0);
    });
});
