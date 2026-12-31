import { flushPromises, mount } from '@vue/test-utils';
import { nextTick } from 'vue';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('vue-i18n', () => ({
    useI18n: () => ({
        t: (key: string, params?: Record<string, unknown>) => (params ? `${key}:${JSON.stringify(params)}` : key),
    }),
}));

import AnnotationMergeDialog from '@/components/AnnotationMergeDialog.vue';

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

function makeSources(overrides: Record<string, unknown> = {}) {
    return {
        err: 'ok',
        enabled: true,
        origin_book_id: 42,
        current_user_id: 1,
        counts: { all: 3, self: 2, users: 3, by_type: { highlight: 1, note: 2 } },
        readers: [
            {
                reader_id: 1,
                name: 'Admin',
                username: 'admin',
                public_count: 1,
                self_private_count: 1,
                self_total_count: 2,
            },
            { reader_id: 2, name: 'Reader Two', username: 'reader2', public_count: 2 },
        ],
        annotations: [
            {
                id: 1,
                reader_id: 1,
                author: 'Admin',
                type: 'note',
                chapter: '第一章',
                quote_preview: '第一句',
                content_preview: '私密想法',
                is_private: true,
                created_at: '2026-12-01T10:00:00',
            },
            {
                id: 2,
                reader_id: 2,
                author: 'Reader Two',
                type: 'highlight',
                chapter: '第二章',
                quote_preview: '第二句',
                content_preview: '',
                is_private: false,
                created_at: '2026-12-02T10:00:00',
            },
        ],
        bottles: [
            {
                id: 11,
                message: '旧留言',
                nickname: '管理员',
                address: '漂流站',
                created_at: '2026-12-01T00:00:00',
            },
        ],
        limits: { bottle_message_max_length: 300, unlocated_threshold: 0, bottle_batch_limit: 20 },
        book: { id: 42, title: '测试书', formats: ['EPUB'], has_epub: true },
        ...overrides,
    };
}

function makeRun(overrides: Record<string, unknown> = {}) {
    return {
        id: 7,
        book_id: 42,
        output_book_id: 99,
        status: 'succeeded',
        scope: 'self',
        mode: 'overwrite',
        stats: { annotations: 1, highlights: 1, unlocated: 1 },
        progress: { stage: 'done', percent: 100 },
        report: {
            unlocated: [
                { id: 5, type: 'note', chapter: '第三章', quoteText: '找不到的句子', reason: 'quote_not_found' },
            ],
            unlocatedCount: 1,
            threshold: 0,
        },
        error_message: '',
        created_at: '2026-12-01T12:00:00',
        can_cancel: false,
        can_rollback: true,
        ...overrides,
    };
}

const mounted: Array<{ unmount: () => void }> = [];

function mountDialog(backend: ReturnType<typeof vi.fn>, props: Record<string, unknown> = {}) {
    const wrapper = mount(AnnotationMergeDialog, {
        attachTo: document.body,
        global: {
            plugins: [vuetify],
        },
        props: {
            modelValue: true,
            book: { id: 42, title: '测试书', files: [{ format: 'EPUB' }] },
            backend,
            ...props,
        },
    });
    mounted.push(wrapper);
    return wrapper;
}

function bodyText() {
    return document.body.textContent || '';
}

function findElement(selector: string) {
    return document.body.querySelector(selector) as HTMLElement | null;
}

function getElement(selector: string) {
    const element = findElement(selector);
    if (!element) throw new Error(`missing element: ${selector}`);
    return element;
}

function setInputValue(selector: string, value: string) {
    const input = findElement(selector) as HTMLInputElement | HTMLTextAreaElement | null;
    if (!input) throw new Error(`missing input: ${selector}`);
    input.value = value;
    input.dispatchEvent(new Event('input', { bubbles: true }));
}

afterEach(() => {
    while (mounted.length) mounted.pop()?.unmount();
    document.body.innerHTML = '';
});

describe('AnnotationMergeDialog.vue', () => {
    it('loads source previews and exposes scope choices without leaking private content', async () => {
        const backend = vi.fn()
            .mockResolvedValueOnce(makeSources())
            .mockResolvedValueOnce({ err: 'ok', runs: [] });
        const wrapper = mountDialog(backend);
        await flushPromises();
        await nextTick();

        expect(backend.mock.calls[0][0]).toBe('/admin/book/42/annotation-merge/sources');
        expect(backend.mock.calls[1][0]).toBe('/admin/book/42/annotation-merge/runs');
        const text = bodyText();
        expect(text).toContain('annotationMerge.title');
        expect(text).toContain('私密想法');
        expect(text).toContain('annotationMerge.previewPrivate');
        expect(text).toContain('Reader Two');
        expect(text).toContain('annotationMerge.readerSelf');
        expect(text).toContain('annotationMerge.privateDerivedNotice');
        expect(text).toContain('annotationMerge.privateDerivedSubmitHint');
        expect(findElement('[data-testid="annotation-merge-private-notice"]')).not.toBeNull();
        expect(findElement('[data-testid="annotation-merge-private-submit-hint"]')).not.toBeNull();

        const scopeGroup = wrapper.findComponent({ name: 'VRadioGroup' });
        const scopeRadios = scopeGroup.findAllComponents({ name: 'VRadio' });
        expect(scopeRadios.map(radio => radio.props('value'))).toEqual(['self', 'all', 'users']);

        await scopeGroup.vm.$emit('update:modelValue', 'users');
        await nextTick();
        expect(findElement('[data-testid="annotation-merge-private-notice"]')).toBeNull();
        expect(findElement('[data-testid="annotation-merge-private-submit-hint"]')).toBeNull();
        const readersSelect = wrapper.findComponent('[data-testid="annotation-merge-readers"]');
        expect(readersSelect.exists()).toBe(true);
        await readersSelect.vm.$emit('update:modelValue', [2]);
        await nextTick();

        expect(getElement('[data-testid="annotation-merge-submit"]').hasAttribute('disabled')).toBe(false);
    });

    it('submits the selected payload and asks for confirmation when too many annotations are unlocated', async () => {
        const backend = vi.fn()
            .mockResolvedValueOnce(makeSources())
            .mockResolvedValueOnce({ err: 'ok', runs: [] })
            .mockResolvedValueOnce({
                err: 'annotation.merge.unlocated_threshold',
                msg: '有 2 条批注未能在正文中定位，超过阈值 0 条；请确认后再生成',
                requiresConfirmation: true,
                unlocatedThreshold: 0,
                report: {
                    unlocated: [
                        { id: 3, type: 'note', chapter: '第一章', quoteText: '找不到一', reason: 'quote_not_found' },
                        { id: 4, type: 'note', chapter: '第二章', quoteText: '找不到二', reason: 'quote_not_found' },
                    ],
                    unlocatedCount: 2,
                    threshold: 0,
                },
                run: makeRun({
                    id: 8,
                    status: 'needs_confirmation',
                    output_book_id: null,
                    stats: {},
                    error_message: '有 2 条批注未能在正文中定位，超过阈值 0 条；请确认后再生成',
                    report: { unlocatedCount: 2, threshold: 0, unlocated: [] },
                    can_rollback: false,
                }),
            })
            .mockResolvedValueOnce({ err: 'ok', runs: [] })
            .mockResolvedValueOnce({
                err: 'ok',
                run: makeRun({ id: 9, output_book_id: 100 }),
            })
            .mockResolvedValueOnce(makeSources())
            .mockResolvedValueOnce({ err: 'ok', runs: [makeRun({ id: 9, output_book_id: 100 })] });
        const wrapper = mountDialog(backend);
        await flushPromises();
        await nextTick();

        getElement('[data-testid="annotation-merge-submit"]').click();
        await flushPromises();
        await nextTick();

        const submitCall = backend.mock.calls[2];
        expect(submitCall[0]).toBe('/admin/book/42/annotation-merge/runs');
        expect(submitCall[1].method).toBe('POST');
        expect(JSON.parse(submitCall[1].body)).toEqual({
            scope: 'self',
            mode: 'overwrite',
            writeProfiles: true,
            readerIds: [],
            bottleMode: 'keep',
            bottleIds: [],
            confirmUnlocated: false,
        });

        const confirmBox = getElement('[data-testid="annotation-merge-needs-confirmation"]');
        expect(confirmBox.textContent).toContain('有 2 条批注未能在正文中定位');

        getElement('[data-testid="annotation-merge-confirm-unlocated"]').click();
        await flushPromises();
        await nextTick();

        const confirmedCall = backend.mock.calls[4];
        expect(confirmedCall[0]).toBe('/admin/book/42/annotation-merge/runs');
        expect(JSON.parse(confirmedCall[1].body).confirmUnlocated).toBe(true);
        expect(wrapper.emitted('created')).toHaveLength(1);
        expect(bodyText()).toContain('annotationMerge.success');
    });

    it('adds, validates and deletes short messages from the bottles tab', async () => {
        const backend = vi.fn()
            .mockResolvedValueOnce(makeSources({ bottles: [] }))
            .mockResolvedValueOnce({ err: 'ok', runs: [] });
        const wrapper = mountDialog(backend);
        await flushPromises();
        await nextTick();

        getElement('[data-testid="annotation-merge-tab-bottles"]').click();
        await nextTick();
        expect(bodyText()).toContain('annotationMerge.bottlesTitle');

        getElement('[data-testid="annotation-merge-bottle-save"]').click();
        await nextTick();
        expect(bodyText()).toContain('annotationMerge.bottleRequired');
        expect(backend.mock.calls.filter(call => String(call[0]).includes('/bottles'))).toHaveLength(0);

        const savedBottle = {
            id: 21,
            message: '漂流寄语',
            nickname: '管理员',
            address: '漂流站',
            created_at: '2026-12-26T08:00:00',
        };
        backend
            .mockResolvedValueOnce({ err: 'ok', bottle: savedBottle })
            .mockResolvedValueOnce(makeSources({ bottles: [savedBottle] }))
            .mockResolvedValueOnce({ err: 'ok', deleted: 21 })
            .mockResolvedValueOnce(makeSources({ bottles: [] }));

        setInputValue('[data-testid="annotation-merge-bottle-message"] textarea', '漂流寄语');
        setInputValue('[data-testid="annotation-merge-bottle-nickname"] input', '管理员');
        setInputValue('[data-testid="annotation-merge-bottle-address"] input', '漂流站');
        await nextTick();
        getElement('[data-testid="annotation-merge-bottle-save"]').click();
        await flushPromises();
        await nextTick();

        const createCall = backend.mock.calls.find(call => call[0] === '/admin/book/42/bottles');
        expect(createCall?.[1].method).toBe('POST');
        expect(JSON.parse(createCall?.[1].body)).toEqual({
            message: '漂流寄语',
            nickname: '管理员',
            address: '漂流站',
        });
        expect(bodyText()).toContain('漂流寄语');
        expect(bodyText()).toContain('annotationMerge.bottleCreated');

        getElement('[data-testid="annotation-merge-bottle-delete-21"]').click();
        await flushPromises();
        await nextTick();
        const deleteCall = backend.mock.calls.find(call => call[0] === '/admin/book/42/bottles/21');
        expect(deleteCall?.[1].method).toBe('DELETE');
        expect(bodyText()).toContain('annotationMerge.bottleDeleted');
        expect(findElement('[data-testid="annotation-merge-bottle-21"]')).toBeNull();
        wrapper.unmount();
    });

    it('shows unlocated reports and rolls back a succeeded run from task history', async () => {
        const run = makeRun();
        const backend = vi.fn()
            .mockResolvedValueOnce(makeSources())
            .mockResolvedValueOnce({ err: 'ok', runs: [run] })
            .mockResolvedValueOnce({
                err: 'ok',
                run: { ...run, status: 'rolled_back', can_rollback: false, can_cancel: false },
            })
            .mockResolvedValueOnce({
                err: 'ok',
                runs: [{ ...run, status: 'rolled_back', can_rollback: false, can_cancel: false }],
            });
        const wrapper = mountDialog(backend);
        await flushPromises();
        await nextTick();

        getElement('[data-testid="annotation-merge-tab-runs"]').click();
        await nextTick();
        await nextTick();
        const report = getElement('[data-testid="annotation-merge-run-report-7"]');
        expect(report.textContent).toContain('找不到的句子');
        expect(getElement('[data-testid="annotation-merge-run-7"]').textContent).toContain('succeeded');
        expect(getElement('[data-testid="annotation-merge-run-status-7"]').textContent).toContain('succeeded');

        getElement('[data-testid="annotation-merge-run-rollback-7"]').click();
        await nextTick();
        expect(findElement('[data-testid="annotation-merge-rollback-confirm-box"]')).not.toBeNull();

        getElement('[data-testid="annotation-merge-rollback-confirm"]').click();
        await flushPromises();
        await nextTick();

        const rollbackCall = backend.mock.calls.find(call => call[0] === '/admin/annotation-merge/runs/7/rollback');
        expect(rollbackCall?.[1].method).toBe('POST');
        expect(bodyText()).toContain('annotationMerge.rollbackDone');
        expect(bodyText()).toContain('rolled_back');
        wrapper.unmount();
    });

    it('hides submission when the source book has no EPUB', async () => {
        const backend = vi.fn()
            .mockResolvedValueOnce(makeSources({
                book: { id: 42, title: '测试书', formats: ['MOBI'], has_epub: false },
            }))
            .mockResolvedValueOnce({ err: 'ok', runs: [] });
        const wrapper = mountDialog(backend);
        await flushPromises();
        await nextTick();

        expect(findElement('[data-testid="annotation-merge-no-epub"]')).not.toBeNull();
        expect(getElement('[data-testid="annotation-merge-submit"]').hasAttribute('disabled')).toBe(true);
        wrapper.unmount();
    });
});
