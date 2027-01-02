// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';
import { mount, flushPromises } from '@vue/test-utils';

const { backendMock, storeState } = vi.hoisted(() => ({
    backendMock: vi.fn(),
    storeState: {
        user: { is_admin: true },
        sys: {},
        setNavbar: vi.fn(),
        bootstrap: vi.fn(),
    },
}));

vi.mock('nuxt/app', () => ({
    useNuxtApp: () => ({ $backend: backendMock }),
    useHead: () => {},
    useRoute: () => ({ path: '/admin/settings' }),
}));

vi.mock('vue-i18n', () => ({
    useI18n: () => ({ t: (key: string) => key }),
}));

vi.mock('@/stores/main', () => ({
    useMainStore: () => storeState,
}));

import GeneralSettingsContent from '@/components/admin/GeneralSettingsContent.vue';

const vuetify = createVuetify({ components, directives });

function settingsPayload(overrides: Record<string, unknown> = {}) {
    return {
        err: 'ok',
        config: {
            SECURITY_SINGLE_SESSION: false,
            SECURITY_FINGERPRINT_BINDING: false,
            SECURITY_CRAWL_ENABLED: false,
            SECURITY_CRAWL_MODE: 'monitor',
            SECURITY_CRAWL_LEVEL: 'standard',
            ...overrides,
        },
    };
}

describe('security settings card', () => {
    beforeEach(() => {
        vi.clearAllMocks();
    });

    afterEach(() => {
        vi.restoreAllMocks();
    });

    it('shows crawl mode and level only when the crawl switch is enabled', async () => {
        backendMock.mockResolvedValue(settingsPayload());
        const wrapper = mount(GeneralSettingsContent, {
            global: { plugins: [vuetify] },
            attachTo: document.body,
        });
        await flushPromises();

        const text = wrapper.text();
        expect(text).toContain('admin.settings.label.singleSession');
        expect(text).toContain('admin.settings.label.fingerprintBinding');
        expect(text).toContain('admin.settings.label.crawlEnabled');
        expect(text).toContain('admin.settings.message.singleSessionInfo');
        expect(text).toContain('admin.settings.message.fingerprintBindingInfo');
        expect(text).toContain('admin.settings.message.crawlInfo');
        expect(text).not.toContain('admin.settings.label.crawlMode');
        expect(text).not.toContain('admin.settings.label.crawlLevel');
        wrapper.unmount();
    });

    it('reveals crawl mode and level when the crawl switch is enabled', async () => {
        backendMock.mockResolvedValue(settingsPayload({ SECURITY_CRAWL_ENABLED: true }));
        const wrapper = mount(GeneralSettingsContent, {
            global: { plugins: [vuetify] },
            attachTo: document.body,
        });
        await flushPromises();

        const text = wrapper.text();
        expect(text).toContain('admin.settings.label.crawlMode');
        expect(text).toContain('admin.settings.label.crawlLevel');
        wrapper.unmount();
    });
});
