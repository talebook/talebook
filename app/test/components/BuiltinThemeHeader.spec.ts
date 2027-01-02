// @vitest-environment nuxt
import { mount } from '@vue/test-utils';
import { mockNuxtImport } from '@nuxt/test-utils/runtime';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';
import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('#i18n', () => ({
    useI18n: () => ({
        locale: { value: 'zh-CN' },
        locales: { value: [{ code: 'zh-CN', name: '简体中文' }] },
        setLocale: vi.fn(),
        t: (key: string) => key,
    }),
}));

const { pushMock, routeState, storeState } = vi.hoisted(() => ({
    pushMock: vi.fn(),
    routeState: { path: '/' },
    storeState: {
        theme: 'light',
        sys: {
            title: 'TaleBook',
            books: 1,
            publishers: 1,
            authors: 1,
            tags: 1,
            formats: 1,
            series: 1,
            users: 1,
            version: 'test',
            friends: [],
            show_sidebar_sys: false,
            show_network_library: true,
        },
        user: {
            is_login: false,
            is_admin: false,
            avatar: '',
        },
        toggleTheme: vi.fn(),
    },
}));

vi.mock('@/stores/main', () => ({
    useMainStore: () => storeState,
}));

mockNuxtImport('useRouter', (original) => {
    return () => ({ ...(original() || {}), push: pushMock });
});

mockNuxtImport('useRoute', (original) => {
    return () => ({ ...(original() || {}), ...routeState });
});

const vuetify = createVuetify({ components, directives });
global.ResizeObserver = require('resize-observer-polyfill');

import BuiltinThemeHeader from '@/components/themes/BuiltinThemeHeader.vue';

function mountHeader(variant: 'light-gray' | 'minimal' | 'graphite' | 'brass' | 'warm-red', compactNavigation = false) {
    return mount({
        components: { BuiltinThemeHeader },
        data: () => ({ variant }),
        template: '<v-app><BuiltinThemeHeader :variant="variant" /></v-app>',
    }, {
        global: { plugins: [vuetify], provide: { compactNavigation } },
    });
}

describe('BuiltinThemeHeader.vue search', () => {
    beforeEach(() => {
        pushMock.mockReset();
        storeState.sys.show_network_library = true;
    });

    it('keeps named icons available in the compact desktop layout even for a text-only theme', async () => {
        const wrapper = mountHeader('minimal', true);
        const menu = wrapper.get('.tb-theme-nav-toggle');
        expect(menu.attributes('aria-expanded')).toBe('false');
        expect(wrapper.find('.navigation-rail [aria-label="navigation.home"] .v-icon').exists()).toBe(true);
        await menu.trigger('click');
        expect(menu.attributes('aria-expanded')).toBe('true');
        expect(wrapper.find('.navigation-rail').exists()).toBe(false);
        expect(wrapper.get('.tb-theme-drawer__list').text()).toContain('navigation.home');
        wrapper.unmount();
    });

    it('uses the search API name query parameter for every shared themed header', async () => {
        const wrapper = mountHeader('minimal');

        await wrapper.get('input[type="search"]').setValue('  百年  ');
        await wrapper.get('form').trigger('submit');

        expect(pushMock).toHaveBeenCalledWith({
            path: '/search',
            query: { name: '百年' },
        });
        wrapper.unmount();
    });

    it('keeps the light-gray field prefix inside the name query value', async () => {
        const wrapper = mountHeader('light-gray');
        const header = wrapper.findComponent(BuiltinThemeHeader).vm as unknown as {
            searchCategory: string;
        };

        header.searchCategory = 'title';
        await wrapper.get('.tb-theme-search input').setValue('author:  加西亚');
        await wrapper.get('.tb-theme-search').trigger('submit');

        expect(pushMock).toHaveBeenCalledWith({
            path: '/search',
            query: { name: 'title:加西亚' },
        });
        wrapper.unmount();
    });

    it('does not navigate for blank input', async () => {
        const wrapper = mountHeader('minimal');

        await wrapper.get('input[type="search"]').setValue('   ');
        await wrapper.get('form').trigger('submit');

        expect(pushMock).not.toHaveBeenCalled();
        wrapper.unmount();
    });
});

describe('BuiltinThemeHeader.vue navigation', () => {
    beforeEach(() => {
        storeState.sys.show_network_library = true;
        storeState.user.is_login = false;
        storeState.user.is_admin = false;
        routeState.path = '/';
    });

    it.each(['light-gray', 'minimal', 'graphite', 'brass', 'warm-red'] as const)(
        'shows My Reading to signed-in users in the %s theme',
        (variant) => {
            storeState.user.is_login = true;
            const wrapper = mountHeader(variant);

            const readingLink = wrapper.findAllComponents({ name: 'VListItem' })
                .find(item => item.text().includes('navigation.myReading'));
            expect(readingLink).toBeDefined();
            expect(readingLink?.props('to')).toBe('/me/shelf');

            wrapper.unmount();
        },
    );

    it('hides My Reading from signed-out users', () => {
        const wrapper = mountHeader('minimal');

        expect(wrapper.text()).not.toContain('navigation.myReading');

        wrapper.unmount();
    });

    it('shows one consolidated library entry regardless of the legacy setting', () => {
        const wrapper = mountHeader('minimal');

        expect(wrapper.text()).toContain('navigation.libraryBrowse');
        expect(wrapper.text()).not.toContain('navigation.networkLibrary');
        storeState.sys.show_network_library = false;
        expect(wrapper.text()).toContain('navigation.libraryBrowse');

        wrapper.unmount();
    });

    it('shows the trash management link only to administrators', () => {
        let wrapper = mountHeader('minimal');
        expect(wrapper.text()).not.toContain('navigation.trash');
        wrapper.unmount();

        storeState.user.is_login = true;
        storeState.user.is_admin = true;
        wrapper = mountHeader('minimal');
        const link = wrapper.findAllComponents({ name: 'VListItem' })
            .find(item => item.text().includes('navigation.trash'));

        expect(link?.props('to')).toBe('/admin/trash');
        wrapper.unmount();
    });

    it('uses the menu icon and fully toggles the light-gray drawer', async () => {
        const wrapper = mountHeader('light-gray');
        const header = wrapper.findComponent(BuiltinThemeHeader).vm as unknown as {
            sidebar: boolean;
        };

        expect(wrapper.find('.tb-theme-nav-toggle .mdi-menu').exists()).toBe(true);
        expect(wrapper.find('.tb-theme-avatar-toggle').exists()).toBe(false);
        expect(header.sidebar).toBe(true);

        await wrapper.get('.tb-theme-nav-toggle').trigger('click');

        expect(header.sidebar).toBe(false);
        expect(wrapper.find('.v-navigation-drawer--rail').exists()).toBe(false);

        await wrapper.get('.tb-theme-nav-toggle').trigger('click');

        expect(header.sidebar).toBe(true);
        wrapper.unmount();
    });

    it.each([
        ['/library/network', 'navigation.libraryBrowse'],
        ['/me/plugins', 'navigation.myReading'],
        ['/admin/settings/plugins', 'navigation.settings'],
    ])('keeps the aggregate navigation entry active on %s', (path, label) => {
        storeState.user.is_login = true;
        storeState.user.is_admin = true;
        routeState.path = path;
        const wrapper = mountHeader('graphite');
        const item = wrapper.findAllComponents({ name: 'VListItem' })
            .find(candidate => candidate.text().includes(label));

        expect(item?.props('active')).toBe(true);
        wrapper.unmount();
    });
});

describe('BuiltinThemeHeader.vue accessibility', () => {
    it('gives the icon-only theme switcher a readable name', () => {
        const wrapper = mountHeader('light-gray');
        expect(wrapper.find('button[aria-label="navigation.switchTheme"]').exists()).toBe(true);
        wrapper.unmount();
    });
});
