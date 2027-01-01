// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const { backend, alert } = vi.hoisted(() => ({
    backend: vi.fn(),
    alert: vi.fn(),
}));

vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key: string) => key }) }));
vi.mock('nuxt/app', () => ({
    useNuxtApp: () => ({ $backend: backend, $alert: alert }),
    useHead: vi.fn(),
}));
vi.mock('@/stores/main', () => ({ useMainStore: () => ({ setNavbar: vi.fn(), sys: { upload: {} } }) }));
vi.mock('@/components/SSLManager.vue', () => ({ default: { template: '<div />' } }));
vi.mock('@/components/RoutePageToolbar.vue', () => ({
    default: { template: '<div><slot name="actions" /></div>' },
}));
vi.mock('@/composables/useSiteLocaleOptions', () => ({
    useSiteLocaleOptions: () => ({ value: [] }),
}));

import GeneralSettingsContent from '@/components/admin/GeneralSettingsContent.vue';

const vuetify = createVuetify({ components, directives });
global.ResizeObserver = require('resize-observer-polyfill');

function settingsResponse(overrides = {}) {
    return {
        err: 'ok',
        sns: [],
        site_url: 'https://books.example',
        settings: {
            FRIENDS: [],
            SOCIALS: [],
            SITE_STATS_ENABLED: false,
            SITE_STATS_CODE: '',
            ...overrides,
        },
    };
}

async function mountSettings(settings = settingsResponse()) {
    backend.mockImplementation(async (path: string, options?: { method?: string }) => {
        if (path === '/admin/settings' && !options?.method) return settings;
        if (path === '/admin/settings' && options?.method === 'POST') return { err: 'ok', rsp: {} };
        if (path === '/admin/trash/size') return { err: 'ok', sizes: { trash: 0, upload: 0 } };
        if (path === '/admin/update') return { err: 'ok', status: {} };
        throw new Error(`unexpected request: ${path}`);
    });
    const wrapper = mount(GeneralSettingsContent, {
        global: {
            plugins: [vuetify],
            mocks: { $t: (key: string) => key },
            stubs: { AdminApplicationUpgrade: true },
        },
        attachTo: document.body,
    });
    await flushPromises();
    return wrapper;
}

describe('admin general settings site stats', () => {
    beforeEach(() => {
        backend.mockReset();
        alert.mockReset();
    });

    afterEach(() => {
        document.body.replaceChildren();
    });

    it('renders the site stats card with code hint and privacy note', async () => {
        const wrapper = await mountSettings(settingsResponse({
            SITE_STATS_ENABLED: true,
            SITE_STATS_CODE: '<script>var a = 1;</script><script src="https://stats.example/s.js"></script>',
        }));

        const section = wrapper.find('section[data-key="siteStats"]');
        expect(section.exists()).toBe(true);
        expect(section.text()).toContain('admin.settings.section.siteStats');
        expect(section.text()).toContain('admin.settings.label.siteStatsEnabled');
        expect(section.text()).toContain('admin.settings.label.siteStatsCode');
        expect(section.text()).toContain('admin.settings.message.siteStatsEnabledHint');
        expect(section.text()).toContain('admin.settings.message.siteStatsPrivacy');
        expect(section.find('textarea').exists()).toBe(true);
        expect(section.find('input[type="checkbox"]').exists()).toBe(true);
    });

    it('shows the disabled state hint and updates it when toggled', async () => {
        const wrapper = await mountSettings();

        const section = wrapper.find('section[data-key="siteStats"]');
        expect(section.text()).toContain('admin.settings.message.siteStatsDisabledHint');

        await section.find('input[type="checkbox"]').setValue(true);
        expect(section.text()).toContain('admin.settings.message.siteStatsEnabledHint');
    });

    it('saves the toggle and dispatches a site stats refresh event', async () => {
        const refresh = vi.fn();
        window.addEventListener('talebook:site-stats-refresh', refresh);
        try {
            const wrapper = await mountSettings();
            const section = wrapper.find('section[data-key="siteStats"]');
            await section.find('input[type="checkbox"]').setValue(true);
            await section.find('textarea').setValue('<script>var a = 1;</script>');

            const saveButton = wrapper.findAll('button').find(button => button.text().includes('admin.settings.button.saveSettings'));
            expect(saveButton).toBeTruthy();
            await saveButton!.trigger('click');
            await flushPromises();

            const postCall = backend.mock.calls.find(([path, options]) => path === '/admin/settings' && options?.method === 'POST');
            expect(postCall).toBeTruthy();
            const body = JSON.parse(postCall![1].body as string);
            expect(body.SITE_STATS_ENABLED).toBe(true);
            expect(body.SITE_STATS_CODE).toBe('<script>var a = 1;</script>');
            expect(alert).toHaveBeenCalledWith('success', 'admin.settings.message.saveSuccess');
            expect(refresh).toHaveBeenCalledTimes(1);
        } finally {
            window.removeEventListener('talebook:site-stats-refresh', refresh);
        }
    });

    it('shows the backend error and does not refresh when validation fails', async () => {
        const refresh = vi.fn();
        window.addEventListener('talebook:site-stats-refresh', refresh);
        try {
            const wrapper = await mountSettings();
            backend.mockImplementation(async (path: string, options?: { method?: string }) => {
                if (path === '/admin/settings' && options?.method === 'POST') {
                    return { err: 'params.site_stats', msg: 'code exceeds 10000 characters' };
                }
                throw new Error(`unexpected request: ${path}`);
            });

            const saveButton = wrapper.findAll('button').find(button => button.text().includes('admin.settings.button.saveSettings'));
            await saveButton!.trigger('click');
            await flushPromises();

            expect(alert).toHaveBeenCalledWith('error', 'code exceeds 10000 characters');
            expect(refresh).not.toHaveBeenCalled();
        } finally {
            window.removeEventListener('talebook:site-stats-refresh', refresh);
        }
    });
});
