// @vitest-environment nuxt
import { mount } from '@vue/test-utils';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';
import { describe, expect, it, vi } from 'vitest';

const { storeState, themeRuntime } = vi.hoisted(() => ({
    storeState: {
        theme: 'light',
        loading: true,
        nav: true,
        alert: { show: false, type: '', msg: '', to: '', link: null },
        user: { is_login: false, is_admin: false },
        sys: { allow: {}, title: 'Talebook' },
        site_title: 'Talebook',
        site_title_template: '%s | talebook',
        bootstrap: vi.fn().mockResolvedValue(undefined),
        setLoading: vi.fn(),
        closeAlert: vi.fn(),
    },
    themeRuntime: {
        ready: { value: true },
        dynamicHeader: {
            value: {
                name: 'TestHeader',
                template: '<header><button type="button">menu</button></header>',
            },
        },
        dynamicFooter: { value: null },
        externalFooter: { value: false },
    },
}));

vi.mock('nuxt/app', async (importOriginal) => {
    const actual = await importOriginal<typeof import('nuxt/app')>();
    return {
        ...actual,
        useRouter: () => ({ push: vi.fn() }),
        useRoute: () => ({ meta: {}, path: '/', fullPath: '/' }),
        useHead: () => {},
    };
});

vi.mock('@/stores/main', () => ({ useMainStore: () => storeState }));
vi.mock('@/composables/useThemeRuntime', () => ({ useThemeRuntime: () => themeRuntime }));

const vuetify = createVuetify({ components, directives });
global.ResizeObserver = require('resize-observer-polyfill');

import DefaultLayout from '@/layouts/default.vue';
import Loading from '@/components/Loading.vue';

function mountLayout() {
    return mount(DefaultLayout, {
        global: {
            plugins: [vuetify],
            mocks: { $t: (key: string) => key },
            stubs: {
                LoginPrompt: true,
                AudiobookPlayer: true,
                WapModeLink: true,
                AppPress: true,
                Upload: true,
                VDialog: { template: '<div><slot /></div>' },
            },
        },
    });
}

describe('main-site accessibility foundation', () => {
    it('offers a localized skip link that is the first focusable control and targets the main landmark', () => {
        const wrapper = mountLayout();
        const skipLink = wrapper.get('a.skip-link');

        expect(skipLink.text()).toBe('accessibility.skipToContent');
        expect(skipLink.attributes('href')).toBe('#main-content');
        const focusable = wrapper.element.querySelectorAll('a[href], button, input, select, textarea, [tabindex]:not([tabindex="-1"])');
        expect(focusable[0]).toBe(skipLink.element);

        const main = wrapper.get('#main-content');
        expect(main.attributes('tabindex')).toBe('-1');
        expect(main.element.tagName).toBe('MAIN');
        wrapper.unmount();
    });

    it('announces the global loading indicator to assistive technology', () => {
        const wrapper = mount(Loading, {
            global: {
                plugins: [vuetify],
                mocks: { $t: (key: string) => key },
            },
        });
        expect(wrapper.attributes('role')).toBe('status');
        expect(wrapper.attributes('aria-live')).toBe('polite');
        expect(wrapper.text()).toContain('book.loading');
        expect(wrapper.find('.v-progress-circular').attributes('aria-hidden')).toBe('true');
        wrapper.unmount();
    });
});
