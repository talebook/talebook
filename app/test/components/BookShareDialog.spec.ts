import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount, VueWrapper } from '@vue/test-utils';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';

vi.mock('vue-i18n', () => ({
    useI18n: () => ({ t: (key: string) => key }),
}));

const { alertMock, backendMock, copyTextMock, downloadImageMock, renderCardMock, storeState } = vi.hoisted(() => ({
    alertMock: vi.fn(),
    backendMock: vi.fn(),
    copyTextMock: vi.fn(),
    downloadImageMock: vi.fn(),
    renderCardMock: vi.fn(),
    storeState: {
        site_title: 'TaleBook',
        sys: {} as Record<string, unknown>,
    },
}));

vi.mock('nuxt/app', () => ({
    useNuxtApp: () => ({ $backend: backendMock, $alert: alertMock }),
}));

vi.mock('@/stores/main', () => ({
    useMainStore: () => storeState,
}));

vi.mock('@/utils/clipboard', () => ({
    copyText: copyTextMock,
}));

vi.mock('@/utils/bookShareCard', () => ({
    renderBookShareCard: renderCardMock,
    downloadImage: downloadImageMock,
    shareCardFileName: (title: string) => `${title}_share-card`,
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

import BookShareDialog from '@/components/BookShareDialog.vue';

const book = {
    id: 12,
    title: 'Shared Book',
    author: 'Shared Author',
    comments: 'A short introduction',
    img: '/get/cover/12.jpg',
};

const activeShare = {
    id: 5,
    book_id: 12,
    token: 'token-5',
    path: '/s/token-5',
    password: 'pw',
    allow_read: true,
    allow_download: false,
    expire_time: null,
    max_views: 0,
    view_count: 2,
    status: 1,
    state: 'active',
};

const mounted: VueWrapper[] = [];

function mountDialog(modelValue = true) {
    const wrapper = mount(BookShareDialog, {
        attachTo: document.body,
        global: { plugins: [vuetify] },
        props: { modelValue, book },
    });
    mounted.push(wrapper);
    return wrapper;
}

function bodyButton(testId: string): HTMLButtonElement {
    const el = document.body.querySelector(`[data-testid="${testId}"]`) as HTMLButtonElement | null;
    if (!el) throw new Error(`button not found: ${testId}`);
    return el;
}

beforeEach(() => {
    storeState.sys = {};
    alertMock.mockReset();
    backendMock.mockReset();
    copyTextMock.mockReset().mockResolvedValue(true);
    downloadImageMock.mockReset();
    renderCardMock.mockReset().mockResolvedValue('data:image/png;base64,card');
});

afterEach(() => {
    while (mounted.length) mounted.pop()?.unmount();
    document.body.innerHTML = '';
});

describe('BookShareDialog.vue', () => {
    it('loads an active share, renders its link and copies it', async () => {
        backendMock.mockResolvedValueOnce({ err: 'ok', share: activeShare });
        const wrapper = mountDialog();
        await flushPromises();

        expect(backendMock).toHaveBeenCalledWith('/admin/share/book/12');
        const link = document.body.querySelector('[data-testid="share-link"] input') as HTMLInputElement | null;
        expect(link).not.toBeNull();
        expect(link?.value).toContain('/s/token-5');
        expect(document.body.textContent).toContain('share.viewsUsed');

        bodyButton('share-copy').click();
        await flushPromises();
        expect(copyTextMock).toHaveBeenCalledWith(expect.stringContaining('/s/token-5'));
        expect(document.body.textContent).toContain('share.copied');
    });

    it('prefers the server-generated share url', async () => {
        storeState.sys = { site_url: 'https://books.example.com/team/books' };
        backendMock.mockResolvedValueOnce({
            err: 'ok',
            share: { ...activeShare, url: 'https://public.example.com/team/books/s/token-5' },
        });
        mountDialog();
        await flushPromises();

        const link = document.body.querySelector('[data-testid="share-link"] input') as HTMLInputElement | null;
        expect(link?.value).toBe('https://public.example.com/team/books/s/token-5');
    });

    it('uses the configured site url when the share has no full url', async () => {
        storeState.sys = { site_url: 'https://books.example.com/team/books' };
        backendMock.mockResolvedValueOnce({ err: 'ok', share: activeShare });
        mountDialog();
        await flushPromises();

        const link = document.body.querySelector('[data-testid="share-link"] input') as HTMLInputElement | null;
        expect(link?.value).toBe('https://books.example.com/team/books/s/token-5');
    });

    it('creates a new share, copies the generated link and emits change', async () => {
        const created = {
            ...activeShare,
            id: 7,
            token: 'new-token',
            path: '/s/new-token',
            password: '',
            view_count: 0,
        };
        backendMock.mockResolvedValueOnce({ err: 'ok', share: null });
        backendMock.mockResolvedValueOnce({ err: 'ok', share: created, msg: 'saved' });
        const wrapper = mountDialog();
        await flushPromises();

        expect(document.body.querySelector('[data-testid="share-submit"]')).not.toBeNull();
        bodyButton('share-submit').click();
        await flushPromises();

        expect(backendMock).toHaveBeenLastCalledWith('/admin/share/book/12', {
            method: 'POST',
            body: JSON.stringify({
                allow_read: true,
                allow_download: false,
                expire_days: 7,
                max_views: 0,
                password: '',
            }),
        });
        expect(copyTextMock).toHaveBeenCalledWith(expect.stringContaining('/s/new-token'));
        expect(wrapper.emitted('changed')?.[0]).toEqual([true]);
        expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([false]);
    });

    it('shows the settings form after creation when copying fails', async () => {
        const created = { ...activeShare, id: 8, token: 'copy-token', path: '/s/copy-token', password: '' };
        copyTextMock.mockResolvedValue(false);
        backendMock.mockResolvedValueOnce({ err: 'ok', share: null });
        backendMock.mockResolvedValueOnce({ err: 'ok', share: created });
        const wrapper = mountDialog();
        await flushPromises();

        bodyButton('share-submit').click();
        await flushPromises();

        expect(document.body.textContent).toContain('share.createCopyFailed');
        expect(wrapper.emitted('update:modelValue')).toBeUndefined();
        const link = document.body.querySelector('[data-testid="share-link"] input') as HTMLInputElement | null;
        expect(link?.value).toContain('/s/copy-token');
        expect(bodyButton('share-card-download')).toBeTruthy();
    });

    it('downloads the generated PNG share card with a safe file name', async () => {
        backendMock.mockResolvedValueOnce({ err: 'ok', share: null });
        const wrapper = mountDialog();
        await flushPromises();

        expect(renderCardMock).toHaveBeenCalledWith(expect.objectContaining({
            title: 'Shared Book',
            author: 'Shared Author',
            qrUrl: expect.stringContaining('/read/12'),
        }));
        bodyButton('share-card-download').click();
        await flushPromises();
        expect(downloadImageMock).toHaveBeenCalledWith('data:image/png;base64,card', 'Shared Book_share-card.png');
    });

    it.each(['expired', 'exhausted'])('recreates a %s share with a fresh link and copies it', async (state) => {
        const inactive = {
            ...activeShare,
            state,
            view_count: state === 'exhausted' ? 1 : 2,
        };
        const recreated = {
            ...activeShare,
            id: 9,
            token: 'fresh-token',
            path: '/s/fresh-token',
            password: '',
            view_count: 0,
        };
        backendMock.mockResolvedValueOnce({ err: 'ok', share: inactive });
        backendMock.mockResolvedValueOnce({ err: 'ok', share: recreated, msg: 'saved' });
        const wrapper = mountDialog();
        await flushPromises();

        expect(document.body.querySelector('[data-testid="share-link"]')).toBeNull();
        const inactiveState = document.body.querySelector('[data-testid="share-inactive-state"]');
        expect(inactiveState?.textContent).toContain(`share.state.${state}`);
        expect(inactiveState?.textContent).toContain('share.recreateHint');
        expect(bodyButton('share-submit').textContent).toContain('share.createAndCopy');

        bodyButton('share-submit').click();
        await flushPromises();

        expect(backendMock).toHaveBeenLastCalledWith('/admin/share/book/12', {
            method: 'POST',
            body: JSON.stringify({
                allow_read: true,
                allow_download: false,
                expire_days: 7,
                max_views: 0,
                password: '',
            }),
        });
        expect(copyTextMock).toHaveBeenCalledWith(expect.stringContaining('/s/fresh-token'));
        expect(wrapper.emitted('changed')?.[0]).toEqual([true]);
        expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([false]);
    });

    it('shows a private-book hint and blocks sharing', async () => {
        backendMock.mockResolvedValueOnce({ err: 'ok', share: null });
        const wrapper = mount(BookShareDialog, {
            attachTo: document.body,
            global: { plugins: [vuetify] },
            props: { modelValue: true, book: { ...book, scope: 'private' } },
        });
        mounted.push(wrapper);
        await flushPromises();

        const hint = document.body.querySelector('[data-testid="share-private-hint"]');
        expect(hint?.textContent).toContain('share.privateBookHint');
        expect(bodyButton('share-submit').disabled).toBe(true);
        bodyButton('share-submit').click();
        await flushPromises();
        expect(backendMock).toHaveBeenCalledTimes(1);
    });

    it('cancels the active share after confirmation', async () => {
        backendMock.mockResolvedValueOnce({ err: 'ok', share: activeShare });
        backendMock.mockResolvedValueOnce({ err: 'ok', msg: 'cancelled' });
        const wrapper = mountDialog();
        await flushPromises();

        bodyButton('share-cancel').click();
        await flushPromises();
        bodyButton('share-cancel-confirm').click();
        await flushPromises();

        expect(backendMock).toHaveBeenLastCalledWith('/admin/share/5/cancel', { method: 'POST' });
        expect(wrapper.emitted('changed')?.[0]).toEqual([false]);
        expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([false]);
        expect(alertMock).toHaveBeenCalledWith('success', 'cancelled');
    });
});
