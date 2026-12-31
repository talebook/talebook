// @vitest-environment nuxt
import { mount } from '@vue/test-utils';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';
import { ref } from 'vue';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { storeState, routerPush } = vi.hoisted(() => ({
    storeState: {
        theme: 'light',
        nav: false,
        alert: {
            show: true,
            type: 'error',
            msg: '',
            to: '' as string | null,
            link: null as null | { href: string; label: string },
        },
        site_title: 'Talebook',
        site_title_template: '%s | talebook',
        bootstrap: vi.fn().mockResolvedValue(undefined),
        setLoading: vi.fn(),
        closeAlert: vi.fn(),
    },
    routerPush: vi.fn(),
}));

const themeRuntime = {
    ready: ref(true),
    dynamicHeader: ref(null),
    dynamicFooter: ref(null),
    externalFooter: ref(false),
};

vi.mock('nuxt/app', async (importOriginal) => {
    const actual = await importOriginal<typeof import('nuxt/app')>();
    return {
        ...actual,
        useRouter: () => ({ push: routerPush }),
        useRoute: () => ({ meta: {}, path: '/' }),
        useHead: () => {},
    };
});

vi.mock('vue-router', async (importOriginal) => {
    const actual = await importOriginal<typeof import('vue-router')>();
    return {
        ...actual,
        useRouter: () => ({ ...(actual.useRouter() || {}), push: routerPush }),
        useRoute: () => ({ ...(actual.useRoute() || {}), meta: {}, path: '/' }),
    };
});

vi.mock('@/stores/main', () => ({
    useMainStore: () => storeState,
}));

vi.mock('@/composables/useThemeRuntime', () => ({
    useThemeRuntime: () => themeRuntime,
}));

const vuetify = createVuetify({ components, directives });
global.ResizeObserver = require('resize-observer-polyfill');

import DefaultLayout from '@/layouts/default.vue';
import BlankLayout from '@/layouts/blank.vue';

function mountLayout(layout) {
    return mount(layout, {
        global: {
            plugins: [vuetify],
            mocks: { $t: (key: string) => key },
            stubs: {
                Loading: true,
                LoginPrompt: true,
                AudiobookPlayer: true,
                WapModeLink: true,
                AppPress: true,
                Upload: true,
                VDialog: { template: '<div class="v-dialog-stub"><slot /></div>' },
            },
        },
    });
}

describe.each([
    ['default layout', DefaultLayout],
    ['blank layout', BlankLayout],
])('%s alert dialog', (_name, layout) => {
    beforeEach(() => {
        storeState.alert = { show: true, type: 'error', msg: '', to: '', link: null };
        routerPush.mockReset();
    });

    it('renders server messages as plain text and never executes HTML payloads', () => {
        const payload = '<img src=x onerror=alert(1)>\n<b>bold</b> & <script>alert(1)</script>';
        storeState.alert.msg = payload;

        const wrapper = mountLayout(layout);
        const message = wrapper.find('.alert-message');

        expect(message.exists()).toBe(true);
        expect(message.element.textContent).toBe(payload);
        expect(message.find('img').exists()).toBe(false);
        expect(message.find('b').exists()).toBe(false);
        expect(message.find('script').exists()).toBe(false);
        expect(wrapper.html()).toContain('&lt;img src=x onerror=alert(1)&gt;');
        wrapper.unmount();
    });

    it('keeps multi-line alerts readable with pre-wrap whitespace', () => {
        storeState.alert.msg = '第一行错误\n第二行细节\n  indented';

        const wrapper = mountLayout(layout);
        const message = wrapper.find('.alert-message');

        expect(message.element.textContent).toBe('第一行错误\n第二行细节\n  indented');
        expect(message.attributes('style')).toContain('white-space: pre-wrap');
        wrapper.unmount();
    });

    it('renders the diagnostic link separately while keeping the message plain text', () => {
        storeState.alert.msg = '服务器启动失败。';
        storeState.alert.link = { href: '/status_page.html', label: '查看详细启动状态' };

        const wrapper = mountLayout(layout);
        const link = wrapper.find('.alert-link');

        expect(wrapper.find('.alert-message').element.textContent).toBe('服务器启动失败。');
        expect(link.exists()).toBe(true);
        expect(link.attributes('href')).toBe('/status_page.html');
        expect(link.attributes('target')).toBe('_blank');
        expect(link.attributes('rel')).toContain('noopener');
        expect(link.text()).toBe('查看详细启动状态');
        expect(wrapper.find('.alert-message a').exists()).toBe(false);
        wrapper.unmount();
    });
});
