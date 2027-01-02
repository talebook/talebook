import { describe, expect, it } from 'vitest';
import { mount } from '@vue/test-utils';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';
import UpNextQueue from '@/components/UpNextQueue.vue';

const vuetify = createVuetify({ components, directives });
global.ResizeObserver = require('resize-observer-polyfill');

const book = (id: number, title: string) => ({
    id,
    title,
    author: `作者${id}`,
    img: `/get/cover/${id}.jpg`,
});

function render(props: Record<string, unknown>) {
    return mount(UpNextQueue, {
        props: { limit: 5, ...props },
        global: {
            plugins: [vuetify],
            mocks: { $t: (key: string) => key },
        },
    });
}

describe('UpNextQueue.vue', () => {
    it('shows loading, error and retry states clearly', async () => {
        const loading = render({ loading: true });
        expect(loading.find('[data-testid="up-next-loading"]').exists()).toBe(true);
        expect(loading.find('[data-testid="up-next-list"]').exists()).toBe(false);

        const failed = render({ error: '加载失败' });
        expect(failed.get('[data-testid="up-next-error"]').text()).toContain('加载失败');
        await failed.get('[data-testid="up-next-retry"]').trigger('click');
        expect(failed.emitted('retry')).toHaveLength(1);
    });

    it('shows the empty state and count when nothing is queued', () => {
        const wrapper = render({ books: [], candidates: [] });
        expect(wrapper.get('[data-testid="up-next-count"]').text()).toBe('shelf.upNext.count');
        expect(wrapper.find('[data-testid="up-next-empty"]').exists()).toBe(true);
        expect(wrapper.find('[data-testid="up-next-list"]').exists()).toBe(false);
    });

    it('renders ordered queue actions and candidate suggestions', async () => {
        const wrapper = render({
            books: [book(1, '第一本'), book(2, '第二本')],
            candidates: [book(3, '候选本')],
        });

        const items = wrapper.findAll('[data-testid="up-next-item"]');
        expect(items).toHaveLength(2);
        expect(items[0].get('[data-testid="up-next-order"]').text()).toBe('1');
        expect(items[1].get('[data-testid="up-next-order"]').text()).toBe('2');
        expect(items[0].get('a.up-next__book-title').attributes('href')).toBe('/book/1');
        expect(items[0].get('[data-testid="up-next-continue"]').attributes('href')).toBe('/read/1');
        expect(items[0].get('[data-testid="up-next-move-up-1"]').attributes('disabled')).toBeDefined();
        expect(items[1].get('[data-testid="up-next-move-down-2"]').attributes('disabled')).toBeDefined();

        await items[0].get('[data-testid="up-next-move-down-1"]').trigger('click');
        expect(wrapper.emitted('move')?.[0]?.[0]).toMatchObject({ id: 1 });
        expect(wrapper.emitted('move')?.[0]?.[1]).toBe(1);

        await items[0].get('[data-testid="up-next-remove-1"]').trigger('click');
        expect(wrapper.emitted('remove')?.[0]?.[0]).toMatchObject({ id: 1 });

        await wrapper.get('[data-testid="up-next-add-3"]').trigger('click');
        expect(wrapper.emitted('add')?.[0]?.[0]).toMatchObject({ id: 3 });
    });

    it('disables queue controls while saving', () => {
        const wrapper = render({
            books: [book(1, '第一本'), book(2, '第二本')],
            candidates: [book(3, '候选本')],
            saving: true,
        });
        expect(wrapper.get('[data-testid="up-next-move-down-1"]').attributes('disabled')).toBeDefined();
        expect(wrapper.get('[data-testid="up-next-remove-1"]').attributes('disabled')).toBeDefined();
        expect(wrapper.get('[data-testid="up-next-add-3"]').attributes('disabled')).toBeDefined();
    });
});
