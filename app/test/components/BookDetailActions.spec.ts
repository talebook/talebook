import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, VueWrapper } from '@vue/test-utils';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';

vi.mock('vue-i18n', () => ({
    useI18n: () => ({ t: (key: string) => key }),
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

import BookDetailActions from '@/components/BookDetailActions.vue';

const ownerBook = {
    id: 1,
    title: 'Test Book',
    files: [
        { format: 'EPUB', size: 1024 },
        { format: 'TXT', size: 2048 },
    ],
    is_owner: true,
    media_type: 'ebook',
    scope: 'public',
};

const mounted: VueWrapper[] = [];

const mountActions = (props = {}) => {
    const wrapper = mount(BookDetailActions, {
        attachTo: document.body,
        global: {
            plugins: [vuetify],
            stubs: {
                RouterLink: {
                    props: ['to'],
                    template: '<a><slot /></a>',
                },
            },
        },
        props: {
            book: ownerBook,
            readerPath: '/read/1',
            hasCompatibleFormats: true,
            canSaveMetadata: true,
            ...props,
        },
    });
    mounted.push(wrapper);
    return wrapper;
};

afterEach(() => {
    while (mounted.length) mounted.pop()?.unmount();
    document.body.innerHTML = '';
});

describe('BookDetailActions.vue', () => {
    it('renders one canonical reader control per task and emits its actions', async () => {
        const wrapper = mountActions();

        expect(wrapper.get('[data-testid="book-action-section"]').element.tagName).toBe('SECTION');
        expect(wrapper.find('[data-testid="book-action-section"].v-card').exists()).toBe(false);
        expect(wrapper.findAll('[data-testid="open-online-reader"]')).toHaveLength(1);
        expect(wrapper.findAll('[data-testid="book-action-download"]')).toHaveLength(1);
        expect(wrapper.findAll('[data-testid="book-action-send"]')).toHaveLength(1);
        expect(wrapper.findAll('[data-testid="open-audiobook"]')).toHaveLength(1);
        expect(wrapper.find('[data-testid="book-action-shelf"]').exists()).toBe(false);
        expect(wrapper.find('[data-testid="book-action-reading-state"]').exists()).toBe(false);

        await wrapper.get('[data-testid="book-action-download"]').trigger('click');
        await wrapper.get('[data-testid="book-action-send"]').trigger('click');

        expect(wrapper.emitted('download')).toHaveLength(1);
        expect(wrapper.emitted('send-to-device')).toHaveLength(1);
    });

    it('offers the exploration entry to every visitor of a real book', async () => {
        const wrapper = mountActions();

        const explore = wrapper.get('[data-testid="book-action-explore"]');
        expect(explore.text()).toContain('book.explore.open');
        await explore.trigger('click');
        expect(wrapper.emitted('explore')).toHaveLength(1);

        while (mounted.length) mounted.pop()?.unmount();
        document.body.innerHTML = '';

        const placeholder = mountActions({ book: { ...ownerBook, id: 0, is_owner: false } });
        expect(placeholder.find('[data-testid="book-action-explore"]').exists()).toBe(false);
    });

    it('groups owner menus without hiding the primary reader controls', async () => {
        const wrapper = mountActions();

        expect(wrapper.get('[data-testid="book-action-process"]').text()).toContain('book.process');
        expect(wrapper.get('[data-testid="book-action-manage"]').text()).toContain('common.manage');
        expect(wrapper.get('[data-testid="open-online-reader"]').exists()).toBe(true);

        await wrapper.get('[data-testid="book-action-process"]').trigger('click');
        await new Promise(resolve => setTimeout(resolve, 0));
        expect(document.body.textContent).toContain('book.convert');
        expect(document.body.textContent).toContain('book.uploadNewFormat');
    });

    it('hides owner actions when the visitor lacks those capabilities', () => {
        const wrapper = mountActions({
            book: { ...ownerBook, is_owner: false },
        });

        expect(wrapper.find('[data-testid="book-action-process"]').exists()).toBe(false);
        expect(wrapper.find('[data-testid="book-action-manage"]').exists()).toBe(false);
        expect(wrapper.get('[data-testid="book-action-download"]').exists()).toBe(true);
        expect(wrapper.get('[data-testid="book-action-send"]').exists()).toBe(true);
    });

    it('shows the external share entry and private-book hint only for admins', async () => {
        const wrapper = mountActions();
        await wrapper.get('[data-testid="book-action-manage"]').trigger('click');
        await new Promise(resolve => setTimeout(resolve, 0));
        expect(document.body.querySelector('[data-testid="book-action-share"]')).toBeNull();
        while (mounted.length) mounted.pop()?.unmount();
        document.body.innerHTML = '';

        const adminWrapper = mountActions({ canShare: true });
        await adminWrapper.get('[data-testid="book-action-manage"]').trigger('click');
        await new Promise(resolve => setTimeout(resolve, 0));
        const shareItem = document.body.querySelector('[data-testid="book-action-share"]') as HTMLElement | null;
        expect(shareItem).not.toBeNull();
        expect(document.body.querySelector('[data-testid="book-action-share-private-hint"]')).toBeNull();
        shareItem?.click();
        await adminWrapper.vm.$nextTick();
        expect(adminWrapper.emitted('share')).toHaveLength(1);
        while (mounted.length) mounted.pop()?.unmount();
        document.body.innerHTML = '';

        const privateWrapper = mountActions({ canShare: true, book: { ...ownerBook, scope: 'private' } });
        await privateWrapper.get('[data-testid="book-action-manage"]').trigger('click');
        await new Promise(resolve => setTimeout(resolve, 0));
        const hint = document.body.querySelector('[data-testid="book-action-share-private-hint"]');
        expect(hint?.textContent).toContain('share.privateBookHint');
    });

    it('shows the annotation merge entry only for administrators and emits it', async () => {
        const regular = mountActions({ isAdmin: false });
        expect(regular.find('[data-testid="book-admin-actions"]').exists()).toBe(false);
        expect(regular.find('[data-testid="book-action-annotation-merge"]').exists()).toBe(false);

        const admin = mountActions({ isAdmin: true });
        const button = admin.get('[data-testid="book-action-annotation-merge"]');
        expect(button.text()).toContain('book.annotationMerge');
        await button.trigger('click');
        expect(admin.emitted('annotation-merge')).toHaveLength(1);
    });

    it('lets an administrator open annotation merging even when they do not own the book', () => {
        const wrapper = mountActions({
            book: { ...ownerBook, is_owner: false },
            isAdmin: true,
        });

        expect(wrapper.find('[data-testid="book-action-process"]').exists()).toBe(false);
        expect(wrapper.find('[data-testid="book-action-manage"]').exists()).toBe(false);
        expect(wrapper.get('[data-testid="book-admin-actions"]').exists()).toBe(true);
        expect(wrapper.get('[data-testid="book-action-annotation-merge"]').exists()).toBe(true);
    });

    it('shows the unsupported state without exposing ebook-only actions for an unreadable comic', () => {
        const wrapper = mountActions({
            book: { ...ownerBook, media_type: 'comic' },
            hasCompatibleFormats: false,
        });

        expect(wrapper.find('[data-testid="open-online-reader"]').exists()).toBe(false);
        expect(wrapper.get('[data-testid="online-reading-unsupported"]').attributes('disabled')).toBeDefined();
        expect(wrapper.find('[data-testid="open-audiobook"]').exists()).toBe(false);
        expect(wrapper.get('[data-testid="book-action-download"]').exists()).toBe(true);
    });
});
