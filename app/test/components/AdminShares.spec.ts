import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount, VueWrapper } from '@vue/test-utils';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';

vi.mock('vue-i18n', () => ({
    useI18n: () => ({ t: (key: string) => key }),
}));

const { alertMock, backendMock, copyTextMock, replaceMock, storeState } = vi.hoisted(() => ({
    alertMock: vi.fn(),
    backendMock: vi.fn(),
    copyTextMock: vi.fn(),
    replaceMock: vi.fn(),
    storeState: {
        user: { is_admin: true },
        setNavbar: vi.fn(),
        bootstrap: vi.fn(),
    },
}));

vi.mock('nuxt/app', () => ({
    useNuxtApp: () => ({ $backend: backendMock, $alert: alertMock }),
    useHead: () => {},
}));

vi.mock('vue-router', () => ({
    useRouter: () => ({ replace: replaceMock }),
}));

vi.mock('@/stores/main', () => ({
    useMainStore: () => storeState,
}));

vi.mock('@/utils/clipboard', () => ({
    copyText: copyTextMock,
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

import AdminSharesPage from '@/pages/admin/shares.vue';

const row = {
    id: 9,
    book_id: 33,
    token: 'tok-33',
    path: '/s/tok-33',
    title: 'Managed Book',
    thumb: '/get/thumb/33.jpg',
    allow_read: true,
    allow_download: true,
    expire_time: null,
    max_views: 3,
    view_count: 1,
    status: 1,
    state: 'active',
    update_time: '2026-12-26T10:00:00',
};

const mounted: VueWrapper[] = [];

function mountPage() {
    const wrapper = mount(AdminSharesPage, {
        attachTo: document.body,
        global: {
            plugins: [vuetify],
            stubs: {
                RouterLink: { template: '<a><slot /></a>' },
            },
        },
    });
    mounted.push(wrapper);
    return wrapper;
}

beforeEach(() => {
    alertMock.mockReset();
    backendMock.mockReset();
    copyTextMock.mockReset().mockResolvedValue(true);
    replaceMock.mockReset();
    storeState.user.is_admin = true;
    storeState.setNavbar.mockReset();
    storeState.bootstrap.mockReset().mockResolvedValue({ err: 'ok' });
});

afterEach(() => {
    while (mounted.length) mounted.pop()?.unmount();
    document.body.innerHTML = '';
});

describe('pages/admin/shares.vue', () => {
    it('loads paginated shares and renders state, views and permissions', async () => {
        backendMock.mockResolvedValueOnce({ err: 'ok', total: 1, shares: [row] });
        const wrapper = mountPage();
        await flushPromises();
        await flushPromises();

        expect(storeState.setNavbar).toHaveBeenCalledWith(true);
        expect(backendMock).toHaveBeenCalledTimes(1);
        const url = backendMock.mock.calls[0][0] as string;
        expect(url).toContain('/admin/shares?');
        expect(url).toContain('start=0');
        expect(url).toContain('limit=10');
        expect(url).toContain('sort=update_time');
        expect(url).toContain('desc=true');
        expect(wrapper.text()).toContain('Managed Book');
        expect(wrapper.text()).toContain('share.state.active');
        expect(wrapper.text()).toContain('1 / 3');
        expect(wrapper.text()).toContain('share.manage.read');
        expect(wrapper.text()).toContain('share.manage.download');
    });

    it('redirects non-admin visitors without requesting the share list', async () => {
        storeState.user.is_admin = false;
        mountPage();
        await flushPromises();

        expect(replaceMock).toHaveBeenCalledWith('/');
        expect(backendMock).not.toHaveBeenCalled();
    });

    it('copies the server-generated share url when available', async () => {
        backendMock.mockResolvedValueOnce({
            err: 'ok',
            total: 1,
            shares: [{ ...row, url: 'https://books.example.com/s/tok-33' }],
        });
        mountPage();
        await flushPromises();
        await flushPromises();

        const copyBtn = document.body.querySelector('[data-testid="share-row-copy"]') as HTMLButtonElement | null;
        expect(copyBtn).not.toBeNull();
        copyBtn?.click();
        await flushPromises();
        expect(copyTextMock).toHaveBeenCalledWith('https://books.example.com/s/tok-33');
    });

    it('copies a share link and runs cancel/delete actions', async () => {
        backendMock.mockResolvedValueOnce({ err: 'ok', total: 1, shares: [row] });
        const wrapper = mountPage();
        await flushPromises();
        await flushPromises();

        const copyBtn = document.body.querySelector('[data-testid="share-row-copy"]') as HTMLButtonElement | null;
        expect(copyBtn).not.toBeNull();
        copyBtn?.click();
        await flushPromises();
        expect(copyTextMock).toHaveBeenCalledWith(expect.stringContaining('/s/tok-33'));
        expect(alertMock).toHaveBeenCalledWith('success', 'share.copied');

        backendMock.mockResolvedValueOnce({ err: 'ok', msg: 'cancelled' });
        backendMock.mockResolvedValueOnce({ err: 'ok', total: 1, shares: [{ ...row, status: 0, state: 'cancelled' }] });
        const cancelBtn = document.body.querySelector('[data-testid="share-row-cancel"]') as HTMLButtonElement | null;
        cancelBtn?.click();
        await flushPromises();
        const confirmBtn = document.body.querySelector('[data-testid="shares-cancel-confirm"]') as HTMLButtonElement | null;
        expect(confirmBtn).not.toBeNull();
        confirmBtn?.click();
        await flushPromises();

        expect(backendMock).toHaveBeenCalledWith('/admin/share/9/cancel', { method: 'POST' });
        expect(alertMock).toHaveBeenCalledWith('success', 'cancelled');

        backendMock.mockResolvedValueOnce({ err: 'ok', msg: 'deleted' });
        backendMock.mockResolvedValueOnce({ err: 'ok', total: 0, shares: [] });
        const deleteBtn = document.body.querySelector('[data-testid="share-row-delete"]') as HTMLButtonElement | null;
        expect(deleteBtn).not.toBeNull();
        deleteBtn?.click();
        await flushPromises();
        const deleteConfirm = document.body.querySelector('[data-testid="shares-delete-confirm"]') as HTMLButtonElement | null;
        expect(deleteConfirm).not.toBeNull();
        deleteConfirm?.click();
        await flushPromises();

        expect(backendMock).toHaveBeenCalledWith('/admin/share/9/delete', { method: 'POST' });
        expect(wrapper.text()).toBeTruthy();
    });
});
