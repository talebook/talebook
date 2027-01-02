import { describe, expect, it, vi } from 'vitest';
import { mount } from '@vue/test-utils';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';

vi.mock('vue-i18n', () => ({
    useI18n: () => ({
        locale: { value: 'zh-CN' },
        t: (key: string, params?: Record<string, unknown>) => {
            if (key === 'annotations.categoryBrowse.categoryOption') return `${params?.name} (${params?.count})`;
            if (key === 'annotations.categoryBrowse.groupLabel') return `Notes in ${params?.title}`;
            if (key === 'annotations.categoryBrowse.openAnnotation') return `Open ${params?.title} at ${params?.chapter}`;
            if (key === 'annotations.categoryBrowse.categoryLabel') return 'Choose a category';
            if (key === 'annotations.categoryBrowse.loadingCategories') return 'Loading categories';
            if (key === 'annotations.categoryBrowse.loadingAnnotations') return 'Loading annotations';
            if (key === 'annotations.categoryBrowse.loadMore') return 'Load more';
            if (key === 'annotations.categoryBrowse.locate') return 'Go to annotation';
            if (key === 'annotations.categoryBrowse.openChapter') return 'Open chapter';
            if (key === 'annotations.chapterOnly') return 'Chapter-level';
            if (key === 'annotations.updatedAt') return `Updated ${params?.time}`;
            if (key === 'annotations.createdAt') return `Created ${params?.time}`;
            if (key === 'annotations.types.note') return 'Note';
            if (key === 'common.retry') return 'Retry';
            return key;
        },
    }),
}));

const { backendMock } = vi.hoisted(() => ({ backendMock: vi.fn() }));

const vuetify = createVuetify({ components, directives });
global.ResizeObserver = require('resize-observer-polyfill');
(globalThis as Record<string, unknown>).visualViewport = {
    addEventListener: () => {}, removeEventListener: () => {},
    width: 1024, height: 768, scale: 1, offsetLeft: 0, offsetTop: 0,
};

import AnnotationCategoryBrowser from '@/components/AnnotationCategoryBrowser.vue';

const categories = [
    { name: '外国文学', annotation_count: 2, book_count: 2 },
    { name: '历史', annotation_count: 1, book_count: 1 },
];

const firstPage = [
    {
        id: 1,
        book_id: 1,
        annotation_type: 'note',
        is_private: true,
        chapter: '第一章',
        cfi: 'epubcfi(/6/4!/4/2)',
        quote_text: '原文引用',
        content: '我的笔记',
        author_name: '读者甲',
        created_at: '2026-08-14T10:00:00',
        updated_at: '2026-08-14T10:00:00',
        book: { id: 1, title: '百年孤独', author: '加西亚·马尔克斯' },
    },
    {
        id: 2,
        book_id: 2,
        annotation_type: 'note',
        is_private: false,
        chapter: '第二章',
        cfi: null,
        quote_text: '',
        content: '章节级笔记',
        author_name: '读者乙',
        created_at: '2026-08-14T10:00:00',
        updated_at: '2026-08-14T10:00:00',
        book: { id: 2, title: '漫漫自由路', author: '纳尔逊·曼德拉' },
    },
];

async function mountBrowser(backend: ReturnType<typeof vi.fn>) {
    const wrapper = mount(AnnotationCategoryBrowser, {
        props: { backend },
        global: { plugins: [vuetify] },
        attachTo: document.body,
    });
    return wrapper;
}

describe('AnnotationCategoryBrowser', () => {
    it('loads categories, selects the first category, and groups annotations by book', async () => {
        backendMock.mockReset();
        backendMock.mockImplementation((url: string) => {
            if (url === '/annotations/categories') {
                return Promise.resolve({ err: 'ok', categories, total: 2 });
            }
            if (url.startsWith('/annotations/categories/%E5%A4%96%E5%9B%BD%E6%96%87%E5%AD%A6')) {
                return Promise.resolve({
                    err: 'ok',
                    category: categories[0],
                    items: firstPage,
                    total: 2,
                    has_more: false,
                    next_cursor: null,
                });
            }
            return Promise.resolve({ err: 'ok', categories: [], items: [] });
        });
        const wrapper = await mountBrowser(backendMock);

        await vi.waitFor(() => expect(backendMock).toHaveBeenCalledWith('/annotations/categories'));
        await vi.waitFor(() => expect(wrapper.text()).toContain('百年孤独'));
        expect(wrapper.text()).toContain('漫漫自由路');
        expect(wrapper.findAll('.annotation-category-group')).toHaveLength(2);
        expect(wrapper.text()).toContain('我的笔记');
        expect(wrapper.text()).toContain('章节级笔记');
        expect(wrapper.text()).toContain('Chapter-level');

        const links = wrapper.findAll('a.annotation-category-card');
        expect(links).toHaveLength(2);
        expect(links[0].attributes('href')).toBe('/read/1?cfi=epubcfi%28%2F6%2F4%21%2F4%2F2%29&chapter=%E7%AC%AC%E4%B8%80%E7%AB%A0');
        expect(links[0].attributes('aria-label')).toBe('Open 百年孤独 at 第一章');
        expect(links[1].attributes('href')).toBe('/read/2?chapter=%E7%AC%AC%E4%BA%8C%E7%AB%A0');
        expect(links[1].text()).toContain('Open chapter');
        wrapper.unmount();
    });

    it('switches category and loads more pages with cursor pagination', async () => {
        backendMock.mockReset();
        const secondPage = [
            {
                ...firstPage[0],
                id: 3,
                content: '第二页笔记',
                book: { id: 1, title: '百年孤独', author: '加西亚·马尔克斯' },
            },
        ];
        backendMock.mockImplementation((url: string) => {
            if (url === '/annotations/categories') {
                return Promise.resolve({ err: 'ok', categories, total: 2 });
            }
            if (url.includes('%E5%A4%96%E5%9B%BD%E6%96%87%E5%AD%A6') && !url.includes('cursor=1')) {
                return Promise.resolve({
                    err: 'ok',
                    category: categories[0],
                    items: firstPage,
                    total: 3,
                    has_more: true,
                    next_cursor: '1',
                });
            }
            if (url.includes('%E5%A4%96%E5%9B%BD%E6%96%87%E5%AD%A6') && url.includes('cursor=1')) {
                return Promise.resolve({
                    err: 'ok',
                    category: categories[0],
                    items: secondPage,
                    total: 3,
                    has_more: false,
                    next_cursor: null,
                });
            }
            if (url.includes('%E5%8E%86%E5%8F%B2')) {
                return Promise.resolve({
                    err: 'ok',
                    category: categories[1],
                    items: [{
                        ...firstPage[0],
                        id: 4,
                        content: '历史分类笔记',
                        book: { id: 3, title: '安徒生童话', author: '安徒生' },
                    }],
                    total: 1,
                    has_more: false,
                    next_cursor: null,
                });
            }
            return Promise.resolve({ err: 'ok', items: [] });
        });
        const wrapper = await mountBrowser(backendMock);
        await vi.waitFor(() => expect(wrapper.text()).toContain('百年孤独'));
        const moreButton = wrapper.findAll('button').find(button => button.text().includes('Load more'));
        expect(moreButton).toBeTruthy();
        await moreButton!.trigger('click');
        await vi.waitFor(() => expect(wrapper.text()).toContain('第二页笔记'));
        expect(backendMock).toHaveBeenCalledWith('/annotations/categories/%E5%A4%96%E5%9B%BD%E6%96%87%E5%AD%A6?group_by=list&limit=20&cursor=1');

        const vm = wrapper.vm as unknown as { selectedCategory: string };
        vm.selectedCategory = '历史';
        await vi.waitFor(() => expect(wrapper.text()).toContain('历史分类笔记'));
        expect(wrapper.text()).not.toContain('第二页笔记');
        expect(backendMock).toHaveBeenCalledWith('/annotations/categories/%E5%8E%86%E5%8F%B2?group_by=list&limit=20');
        wrapper.unmount();
    });

    it('renders loading, empty, error, and retry states', async () => {
        backendMock.mockReset();
        backendMock.mockImplementation(() => new Promise(() => {}));
        const loading = await mountBrowser(backendMock);
        expect(loading.text()).toContain('Loading categories');
        loading.unmount();

        backendMock.mockReset();
        backendMock.mockResolvedValue({ err: 'ok', categories: [], total: 0 });
        const empty = await mountBrowser(backendMock);
        await vi.waitFor(() => expect(empty.find('[role="status"]').exists() || empty.text().includes('categoriesEmptyTitle')).toBe(true));
        expect(empty.text()).toContain('categoriesEmptyTitle');
        empty.unmount();

        backendMock.mockReset();
        backendMock.mockResolvedValueOnce({ err: 'params.invalid', msg: 'bad' });
        backendMock.mockResolvedValueOnce({ err: 'ok', categories, total: 2 });
        backendMock.mockResolvedValueOnce({ err: 'ok', items: firstPage, total: 2, has_more: false });
        const failed = await mountBrowser(backendMock);
        await vi.waitFor(() => expect(failed.text()).toContain('bad'));
        const retry = failed.findAll('button').find(button => button.text().includes('Retry'));
        expect(retry).toBeTruthy();
        await retry!.trigger('click');
        await vi.waitFor(() => expect(failed.text()).toContain('百年孤独'));
        failed.unmount();
    });
});
