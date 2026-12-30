import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount, VueWrapper } from '@vue/test-utils';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';

vi.mock('vue-i18n', () => ({
    useI18n: () => ({ t: (key: string, params?: Record<string, unknown>) => params ? `${key}:${JSON.stringify(params)}` : key, locale: { value: 'zh-CN' } }),
}));

const { backendMock } = vi.hoisted(() => ({ backendMock: vi.fn() }));

vi.mock('nuxt/app', () => ({
    useNuxtApp: () => ({ $backend: backendMock }),
    useHead: () => {},
}));

const vuetify = createVuetify({ components, directives });
global.ResizeObserver = require('resize-observer-polyfill');
(globalThis as Record<string, unknown>).visualViewport = {
    addEventListener: () => {},
    removeEventListener: () => {},
    width: 1024,
    height: 768,
    scale: 1,
    offsetLeft: 0,
    offsetTop: 0,
};

import ShareLanding from '@/components/ShareLanding.vue';

const baseInfo = {
    err: 'ok',
    site_title: 'My Library',
    title: 'Shared Title',
    author: 'Shared Author',
    comments: '<p>A description</p>',
    img: '/get/cover/12.jpg',
    thumb: '/get/thumb/12.jpg',
    allow_read: true,
    allow_download: true,
    readable: true,
    need_password: false,
    granted: false,
    expire_time: null,
};

const grantedInfo = {
    ...baseInfo,
    granted: true,
    book_id: 12,
    files: [
        { format: 'EPUB', size: 2048, href: '/api/book/12.EPUB' },
        { format: 'PDF', size: 4096, href: '/api/book/12.PDF' },
    ],
};

const mounted: VueWrapper[] = [];

function mountLanding(token = 'tok-1') {
    const wrapper = mount(ShareLanding, {
        attachTo: document.body,
        global: { plugins: [vuetify] },
        props: { token },
    });
    mounted.push(wrapper);
    return wrapper;
}

beforeEach(() => {
    backendMock.mockReset();
});

afterEach(() => {
    while (mounted.length) mounted.pop()?.unmount();
    document.body.innerHTML = '';
});

describe('ShareLanding.vue', () => {
    it('shows title, author and expiry, then grants a password-free share once', async () => {
        backendMock.mockResolvedValueOnce({ ...baseInfo, need_password: false, granted: false });
        backendMock.mockResolvedValueOnce({ ...grantedInfo });
        const wrapper = mountLanding();
        await flushPromises();

        expect(backendMock).toHaveBeenNthCalledWith(1, '/share/tok-1');
        expect(backendMock).toHaveBeenNthCalledWith(2, '/share/tok-1/verify', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ password: '' }),
        });
        expect(wrapper.get('[data-testid="share-landing-title"]').text()).toBe('Shared Title');
        expect(wrapper.get('[data-testid="share-landing-author"]').text()).toBe('Shared Author');
        expect(wrapper.get('[data-testid="share-landing-expiry"]').text()).toContain('share.landing.neverExpires');
        expect(wrapper.get('[data-testid="share-read"]').attributes('href')).toBe('/read/12');
        const downloads = wrapper.findAll('[data-testid="share-download"]');
        expect(downloads).toHaveLength(2);
        expect(downloads[0].attributes('href')).toBe('/api/book/12.EPUB');
        expect(wrapper.text()).not.toContain('pw');
        expect(wrapper.text()).not.toContain('password');
    });

    it('shows the password form and displays feedback for bad password and lockout', async () => {
        backendMock.mockResolvedValueOnce({ ...baseInfo, need_password: true, granted: false });
        backendMock.mockResolvedValueOnce({ err: 'share.bad_password', msg: 'bad password' });
        backendMock.mockResolvedValueOnce({ err: 'share.locked', msg: 'too many attempts' });
        const wrapper = mountLanding();
        await flushPromises();

        expect(backendMock).toHaveBeenCalledTimes(1);
        const input = wrapper.get('[data-testid="share-password-input"] input');
        await input.setValue('wrong');
        await wrapper.get('form').trigger('submit.prevent');
        await flushPromises();
        expect(backendMock).toHaveBeenLastCalledWith('/share/tok-1/verify', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ password: 'wrong' }),
        });
        expect(wrapper.get('[data-testid="share-landing-error"]').text()).toContain('bad password');

        await wrapper.get('form').trigger('submit.prevent');
        await flushPromises();
        expect(wrapper.get('[data-testid="share-landing-error"]').text()).toContain('too many attempts');
        expect(wrapper.get('[data-testid="share-password-submit"]').attributes('disabled')).toBeDefined();
    });

    it('hides download actions when only reading is allowed and hides reading when no readable format exists', async () => {
        backendMock.mockResolvedValueOnce({
            ...baseInfo,
            allow_read: true,
            allow_download: false,
            readable: false,
            granted: true,
            book_id: 12,
            files: [],
        });
        const wrapper = mountLanding();
        await flushPromises();

        expect(wrapper.find('[data-testid="share-read"]').exists()).toBe(false);
        expect(wrapper.find('[data-testid="share-download-list"]').exists()).toBe(false);
        expect(wrapper.get('[data-testid="share-landing-read-unavailable"]').text()).toContain('share.landing.readUnavailable');
    });

    it('renders the invalid state for an expired or cancelled share', async () => {
        backendMock.mockResolvedValueOnce({ err: 'share.invalid', msg: 'invalid' });
        const wrapper = mountLanding();
        await flushPromises();

        expect(wrapper.find('[data-testid="share-landing-invalid"]').exists()).toBe(true);
        expect(wrapper.text()).toContain('share.landing.invalidTitle');
    });

    it('shows a retry state when the network request fails', async () => {
        backendMock.mockRejectedValueOnce(new Error('network down'));
        backendMock.mockResolvedValueOnce({ ...baseInfo, granted: true, book_id: 12, files: [] });
        const wrapper = mountLanding();
        await flushPromises();

        expect(wrapper.find('[data-testid="share-landing-load-error"]').exists()).toBe(true);
        await wrapper.get('[data-testid="share-landing-retry"]').trigger('click');
        await flushPromises();
        expect(wrapper.find('[data-testid="share-landing-title"]').exists()).toBe(true);
    });
});
