import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';
import SearchAdvancedPanel from '@/components/SearchAdvancedPanel.vue';

vi.mock('vue-i18n', () => ({
    useI18n: () => ({
        t: (key: string, params?: Record<string, string | number>) => {
            if (params && 'value' in params) return `${key}:${params.value}`;
            return key;
        },
    }),
}));

const { backendMock } = vi.hoisted(() => ({ backendMock: vi.fn() }));
vi.mock('nuxt/app', () => ({
    useNuxtApp: () => ({ $backend: backendMock }),
}));

const vuetify = createVuetify({ components, directives });
global.ResizeObserver = require('resize-observer-polyfill');

const filters = {
    schema_version: 1,
    match: 'all',
    clauses: [{ field: 'title', op: 'contains', value: '童话', negate: false }],
};

function mountPanel(props: Record<string, unknown> = {}) {
    return mount({
        components: { SearchAdvancedPanel },
        setup() {
            return {
                panelProps: {
                    filters: null,
                    clauses: [],
                    serverErrors: [],
                    sort: '',
                    order: '',
                    loading: false,
                    open: false,
                    ...props,
                },
            };
        },
        template: '<v-app><SearchAdvancedPanel ref="panel" v-bind="panelProps" /></v-app>',
    }, {
        attachTo: document.body,
        global: { plugins: [vuetify] },
    });
}

function panelOf(wrapper: ReturnType<typeof mountPanel>) {
    return wrapper.findComponent(SearchAdvancedPanel);
}

function setInput(testid: string, value: string) {
    const input = document.querySelector<HTMLInputElement>(`[data-testid="${testid}"] input`);
    expect(input).not.toBeNull();
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set;
    setter?.call(input, value);
    input!.dispatchEvent(new Event('input', { bubbles: true }));
}

function click(testid: string) {
    const button = document.querySelector<HTMLElement>(`[data-testid="${testid}"]`);
    expect(button).not.toBeNull();
    button!.click();
}

beforeEach(() => {
    backendMock.mockReset();
    backendMock.mockResolvedValue({ err: 'ok', fields: [], limits: { max_clauses: 20 } });
});

afterEach(() => {
    document.body.innerHTML = '';
});

describe('SearchAdvancedPanel.vue', () => {
    it('shows removable chips and toggles sort/order controls', async () => {
        const wrapper = mountPanel({
            filters,
            clauses: [{ index: 0, kind: 'filter', text: '书名包含“童话”', canonical: 'title:"童话"' }],
            sort: 'rating',
            order: 'desc',
        });
        await flushPromises();

        expect(panelOf(wrapper).text()).toContain('书名包含“童话”');
        await wrapper.get('[data-testid="search-chip-0"] .v-chip__close').trigger('click');
        expect(panelOf(wrapper).emitted('remove-clause')?.[0]?.[0]).toMatchObject({ kind: 'filter', index: 0 });

        await wrapper.get('[data-testid="advanced-order"]').trigger('click');
        expect(panelOf(wrapper).emitted('update-sort')?.[0]?.[0]).toEqual({ sort: 'rating', order: 'asc' });

        const sortSelect = wrapper.findAllComponents({ name: 'VSelect' })
            .find(component => component.props('label') === 'searchAdvanced.sortLabel');
        expect(sortSelect).toBeTruthy();
        sortSelect!.vm.$emit('update:modelValue', 'title');
        expect(panelOf(wrapper).emitted('update-sort')?.[1]?.[0]).toEqual({ sort: 'title', order: 'asc' });

        sortSelect!.vm.$emit('update:modelValue', 'relevance');
        expect(panelOf(wrapper).emitted('update-sort')?.[2]?.[0]).toEqual({ sort: '', order: '' });
        wrapper.unmount();
    });

    it('opens the drawer and emits normalized filters when applied', async () => {
        const wrapper = mountPanel({ open: true });
        await flushPromises();

        expect(document.querySelector('[data-testid="advanced-drawer"]')).not.toBeNull();
        expect(panelOf(wrapper).text()).toContain('searchAdvanced.title');
        setInput('advanced-value-0', '童话');
        await flushPromises();
        click('advanced-apply');
        await flushPromises();

        expect(panelOf(wrapper).emitted('apply')?.[0]?.[0]).toEqual({
            filters: {
                schema_version: 1,
                match: 'all',
                clauses: [{ field: 'title', op: 'contains', value: '童话', negate: false }],
            },
        });
        wrapper.unmount();
    });

    it('adds a range condition, switches match mode, and keeps exclude state', async () => {
        const wrapper = mountPanel({ open: true });
        await flushPromises();
        click('advanced-add');
        await flushPromises();

        const selects = wrapper.findAllComponents({ name: 'VSelect' });
        const matchSelect = selects.find(component => component.props('label') === 'searchAdvanced.matchLabel');
        matchSelect!.vm.$emit('update:modelValue', 'any');
        const fieldSelect = selects.find(component => component.props('data-testid') === 'advanced-field-1')
            || wrapper.findAllComponents({ name: 'VSelect' }).filter(component => component.props('modelValue') === 'title')[1];
        expect(fieldSelect).toBeTruthy();
        fieldSelect!.vm.$emit('update:modelValue', 'rating');
        await flushPromises();
        expect(document.querySelector('[data-testid="advanced-min-1"] input')).not.toBeNull();
        setInput('advanced-value-0', '童话');
        setInput('advanced-min-1', '4');
        const negate = document.querySelector<HTMLInputElement>('[data-testid="advanced-negate-1"] input');
        negate?.click();
        await flushPromises();
        click('advanced-apply');
        await flushPromises();

        expect(panelOf(wrapper).emitted('apply')?.[0]?.[0]).toEqual({
            filters: {
                schema_version: 1,
                match: 'any',
                clauses: [
                    { field: 'title', op: 'contains', value: '童话', negate: false },
                    { field: 'rating', op: 'range', min: 4, max: null, negate: true },
                ],
            },
        });
        wrapper.unmount();
    });

    it('uses capability sort fields and field ops from the fields endpoint', async () => {
        backendMock.mockResolvedValue({
            err: 'ok',
            fields: [
                { name: 'title', type: 'text', ops: ['exact'], negate: true },
                { name: 'tag', type: 'text', ops: ['contains'], negate: true },
                { name: 'rating', type: 'rating', ops: ['range'], min: 0, max: 5, negate: true },
            ],
            text_ops: ['contains', 'exact'],
            sort: {
                fields: [
                    { name: 'title', label: 'TITLE' },
                    { name: 'tag', label: 'TAG' },
                    { name: 'rating', label: 'RATING' },
                ],
                orders: ['asc', 'desc'],
                default: 'relevance',
            },
            limits: { max_clauses: 20, max_rating: 5 },
        });
        const wrapper = mountPanel({ open: true, sort: 'tag', order: 'asc' });
        await flushPromises();

        const sortSelect = wrapper.findAllComponents({ name: 'VSelect' })
            .find(component => component.props('label') === 'searchAdvanced.sortLabel');
        expect(sortSelect).toBeTruthy();
        expect(sortSelect!.props('modelValue')).toBe('tag');
        expect(sortSelect!.props('items')).toEqual(expect.arrayContaining([
            { value: 'tag', title: 'TAG' },
            { value: 'rating', title: 'RATING' },
        ]));

        const opSelect = wrapper.findAllComponents({ name: 'VSelect' })
            .find(component => component.props('label') === 'searchAdvanced.operator');
        expect(opSelect).toBeTruthy();
        expect(opSelect!.props('items')).toEqual([
            { value: 'exact', title: 'searchAdvanced.textExact' },
        ]);
        wrapper.unmount();
    });

    it('validates locally, displays field errors, and emits a clear when reset', async () => {
        const wrapper = mountPanel({
            open: true,
            filters,
            serverErrors: [{ path: 'filters.clauses[0].value', code: 'value.required', message: '请输入筛选值' }],
        });
        await flushPromises();
        expect(document.querySelector('[data-testid="advanced-errors"]')?.textContent).toContain('请输入筛选值');
        expect(document.querySelector('[data-testid="advanced-clause-error-0"]')?.textContent).toContain('请输入筛选值');

        setInput('advanced-value-0', '');
        await flushPromises();
        click('advanced-apply');
        await flushPromises();
        expect(panelOf(wrapper).emitted('apply')).toBeUndefined();
        const local = document.querySelector('[data-testid="advanced-errors"]')?.textContent || '';
        expect(local).toContain('searchAdvanced.errorValueRequired');

        click('advanced-reset');
        await flushPromises();
        expect(panelOf(wrapper).emitted('apply')?.[0]?.[0]).toEqual({ filters: null });
        wrapper.unmount();
    });
});
