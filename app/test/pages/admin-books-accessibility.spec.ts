import { flushPromises, mount } from '@vue/test-utils';
import { nextTick } from 'vue';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('vue-i18n', () => ({
    useI18n: () => ({ t: (key: string) => key }),
}));

const { backend, alertMock, storeState } = vi.hoisted(() => ({
    backend: vi.fn(),
    alertMock: vi.fn(),
    storeState: {
        user: { can_merge_books: false },
        setNavbar: vi.fn(),
    },
}));

vi.mock('nuxt/app', () => ({
    useNuxtApp: () => ({ $backend: backend, $alert: alertMock }),
    useHead: () => {},
}));

vi.mock('@/stores/main', () => ({
    useMainStore: () => storeState,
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

import AdminBooksPage from '@/pages/admin/books.vue';

const row = {
    id: 7,
    title: '测试书',
    authors: ['测试作者'],
    rating: 8,
    publisher: '测试出版社',
    tags: ['标签一', '标签二'],
    comments: '测试简介',
    img: '/get/cover/7.jpg',
    status: 'ready',
    timestamp: '2026-01-01 00:00:00',
};

function mountPage() {
    return mount({
        components: { AdminBooksPage },
        template: '<v-app><AdminBooksPage /></v-app>',
    }, {
        attachTo: document.body,
        global: { plugins: [vuetify], stubs: { transition: false } },
    });
}

async function settle() {
    await flushPromises();
    await nextTick();
    await new Promise(resolve => setTimeout(resolve, 30));
    await flushPromises();
    await nextTick();
}

function dialog() {
    return document.body.querySelector('[role="dialog"]') as HTMLElement | null;
}

function buttonIn(root: ParentNode, text: string) {
    return Array.from(root.querySelectorAll('button')).find(button => button.textContent?.includes(text));
}

describe('admin books accessibility', () => {
    beforeEach(() => {
        backend.mockReset();
        alertMock.mockReset();
        backend.mockImplementation(async (url: string) => {
            if (url.startsWith('/admin/book/list')) {
                return { err: 'ok', total: 1, items: [row] };
            }
            return { err: 'ok', msg: 'ok' };
        });
    });

    afterEach(() => {
        document.body.innerHTML = '';
    });

    it('exposes editable cells as labeled buttons and names dialogs', async () => {
        const wrapper = mountPage();
        await settle();

        expect(wrapper.get('h1').text()).toContain('admin.books.title');
        const cellButtons = wrapper.findAll('button.cell-edit-button');
        expect(cellButtons.length).toBeGreaterThanOrEqual(6);
        const cover = wrapper.get('button.cover-edit-button');
        expect(cover.attributes('aria-label')).toContain('book.cover');
        expect(cover.attributes('aria-label')).toContain('测试书');
        expect(wrapper.find('[role="status"]').exists()).toBe(true);

        const titleButton = cellButtons.find(button => button.text().includes('测试书'))!;
        expect(titleButton.element.tagName).toBe('BUTTON');
        await titleButton.trigger('click');
        await settle();

        const editDialog = dialog();
        expect(editDialog).toBeTruthy();
        expect(editDialog!.getAttribute('aria-labelledby')).toBe('book-edit-dialog-title');
        expect(editDialog!.querySelector('#book-edit-dialog-title')?.textContent).toContain('admin.books.label.title');
        expect(editDialog!.contains(document.activeElement)).toBe(true);

        buttonIn(editDialog!, 'common.cancel')!.click();
        await settle();
        expect(dialog()).toBeNull();
        expect(document.activeElement).toBe(titleButton.element);
        wrapper.unmount();
    });

    it('returns focus to the cover trigger and labels the rating field', async () => {
        const wrapper = mountPage();
        await settle();

        const cover = wrapper.get('button.cover-edit-button');
        await cover.trigger('click');
        await settle();
        const coverDialog = dialog();
        expect(coverDialog?.getAttribute('aria-labelledby')).toBe('book-cover-dialog-title');

        buttonIn(coverDialog!, 'common.cancel')!.click();
        await settle();
        expect(document.activeElement).toBe(cover.element);

        const ratingButton = wrapper.findAll('button.cell-edit-button')
            .find(button => button.text().includes('admin.books.label.star'))!;
        await ratingButton.trigger('click');
        await settle();
        const ratingDialog = dialog();
        expect(ratingDialog!.querySelector('.v-rating')?.getAttribute('aria-label')).toBe('admin.books.label.rating');
        wrapper.unmount();
    });
});
