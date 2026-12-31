// @vitest-environment nuxt
import { flushPromises, mount } from '@vue/test-utils';
import { mockNuxtImport } from '@nuxt/test-utils/runtime';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';
import { describe, expect, it, vi } from 'vitest';
import { nextTick } from 'vue';

vi.mock('vue-i18n', async importOriginal => ({
    ...await importOriginal<typeof import('vue-i18n')>(),
    useI18n: () => ({
        t: (key: string) => key,
        n: (value: number) => String(value),
    }),
}));

const { alertMock, backendMock, pushMock, storeState } = vi.hoisted(() => ({
    alertMock: vi.fn(),
    backendMock: vi.fn(),
    pushMock: vi.fn(),
    storeState: {
        sys: {
            upload: {
                max_books: 10,
                chunk_enabled: true,
                chunk_threshold: 8 * 1024 * 1024,
                chunk_size: 4 * 1024 * 1024,
            },
        },
    },
}));

mockNuxtImport('useNuxtApp', (original) => {
    const proxies = new WeakMap<object, unknown>();
    return () => {
        const app = original();
        if (!app) return app;
        let proxy = proxies.get(app);
        if (!proxy) {
            proxy = new Proxy(app, {
                get(target, prop) {
                    if (prop === '$backend') return backendMock;
                    if (prop === '$alert') return alertMock;
                    return Reflect.get(target, prop, target);
                },
            });
            proxies.set(app, proxy);
        }
        return proxy;
    };
});

mockNuxtImport('useRouter', (original) => {
    return () => ({ ...(original() || {}), push: pushMock });
});

vi.mock('@/stores/main', () => ({
    useMainStore: () => storeState,
}));

const vuetify = createVuetify({ components, directives });
global.ResizeObserver = require('resize-observer-polyfill');

import Upload from '@/components/Upload.vue';

function makeFakeFile(name: string, size = 1024): File {
    const file = new File(['x'], name);
    Object.defineProperty(file, 'size', { value: size });
    file.slice = () => new Blob(['x']);
    return file;
}

function mountUpload(settings: Partial<typeof storeState.sys.upload> = {}) {
    alertMock.mockReset();
    backendMock.mockReset();
    pushMock.mockReset();
    storeState.sys.upload = {
        max_books: 10,
        chunk_enabled: true,
        chunk_threshold: 8 * 1024 * 1024,
        chunk_size: 4 * 1024 * 1024,
        ...settings,
    };
    const wrapper = mount(Upload, {
        global: {
            plugins: [vuetify],
            stubs: {
                VDialog: {
                    emits: ['update:modelValue'],
                    template: '<div><slot name="activator" :props="{ onClick: () => $emit(\'update:modelValue\', true) }" /><slot /></div>',
                },
            },
        },
    });
    const input = wrapper.get('input[type="file"]');
    return {
        wrapper,
        input,
        open: () => wrapper.get('button[aria-label="messages.uploadBooks"]').trigger('click'),
        select: async (...files: File[]) => {
            Object.defineProperty(input.element, 'files', { value: files, configurable: true });
            await input.trigger('change');
        },
        start: () => wrapper.findAll('button').find(button => button.text() === 'actions.upload')!,
    };
}

describe('Upload.vue', () => {
    it('accepts multiple files, including comic containers', () => {
        const { wrapper, input } = mountUpload();
        expect(input.attributes()).toHaveProperty('multiple');
        expect(wrapper.text()).toContain('book.supportedFormatsUpload');
        expect(input.attributes('accept')).toContain('.cbz');
        expect(input.attributes('accept')).toContain('.cbr');
        wrapper.unmount();
    });

    it('keeps the single-file picker when the administrator sets a limit of 1', () => {
        const { wrapper, input, start } = mountUpload({ max_books: 1 });
        expect(input.attributes()).not.toHaveProperty('multiple');
        expect(start().attributes()).toHaveProperty('disabled');
        expect(backendMock).not.toHaveBeenCalled();
        wrapper.unmount();
    });

    it.each(['djvu', 'uvz', 'epub'])('uploads a single %s directly and opens its book page', async (format) => {
        const { wrapper, input, open, select, start } = mountUpload();
        await open();
        expect(input.attributes('accept')?.split(',')).toContain('.' + format);
        backendMock.mockResolvedValue({ err: 'ok', book_id: 42 });

        await select(makeFakeFile('古籍.' + format));
        await start().trigger('click');
        await flushPromises();

        expect(backendMock).toHaveBeenCalledExactlyOnceWith('/book/upload', expect.objectContaining({ method: 'POST' }));
        const file = backendMock.mock.calls[0][1].body.get('ebook');
        expect(file.name).toBe(encodeURIComponent('古籍.' + format));
        expect(pushMock).toHaveBeenCalledWith('/book/42');
        wrapper.unmount();
    });

    it('still opens the existing book for a duplicate single upload', async () => {
        const { wrapper, open, select, start } = mountUpload();
        backendMock.mockResolvedValue({ err: 'samebook', book_id: 42, msg: 'already exists' });
        await open();
        await select(makeFakeFile('existing.epub'));
        await start().trigger('click');
        await flushPromises();

        expect(pushMock).toHaveBeenCalledWith('/book/42');
        expect(alertMock).toHaveBeenCalledWith('error', 'already exists', '/book/42');
        wrapper.unmount();
    });

    it('rejects a selection above the limit and keeps the pending files', async () => {
        const { wrapper, select, start } = mountUpload({ max_books: 2 });
        const first = makeFakeFile('first.epub');
        const second = makeFakeFile('second.epub');
        const third = makeFakeFile('third.epub');

        await select(first, second, third);
        expect(start().attributes()).toHaveProperty('disabled');
        expect(wrapper.get('[role="alert"]').text()).toBe('messages.uploadTooManyFiles');
        expect(wrapper.findAll('.upload-row')).toHaveLength(0);
        await select(first);
        await select(second, third);
        expect(wrapper.findAll('.upload-row')).toHaveLength(1);
        expect(wrapper.text()).toContain('first.epub');
        expect(backendMock).not.toHaveBeenCalled();

        await select(second);
        expect(wrapper.findAll('.upload-row')).toHaveLength(2);
        expect(wrapper.find('[role="alert"]').exists()).toBe(false);
        await wrapper.get('button[aria-label="messages.removeUploadFile"]').trigger('click');
        expect(wrapper.text()).not.toContain('first.epub');
        wrapper.unmount();
    });

    it('uses both transports in a batch and keeps results after partial failure', async () => {
        const { wrapper, open, select, start } = mountUpload({
            max_books: 4,
            chunk_threshold: 2 * 1024 * 1024,
            chunk_size: 1024 * 1024,
        });
        const stateAtComplete: string[] = [];
        backendMock
            .mockResolvedValueOnce({ err: 'params.format', msg: 'invalid file' })
            .mockResolvedValueOnce({ err: 'ok' })
            .mockResolvedValueOnce({ err: 'ok' })
            .mockResolvedValueOnce({ err: 'ok' })
            .mockImplementationOnce(async () => {
                await nextTick();
                stateAtComplete.push(wrapper.get('.upload-row:nth-child(2)').text());
                return { err: 'ok', book_id: 77 };
            })
            .mockRejectedValueOnce(new Error('offline'))
            .mockResolvedValueOnce({ err: 'samebook', book_id: 55 });

        await open();
        await select(
            makeFakeFile('broken.epub'),
            makeFakeFile('big.epub', 3 * 1024 * 1024),
            makeFakeFile('offline.epub'),
            makeFakeFile('duplicate.epub'),
        );
        await start().trigger('click');
        await flushPromises();

        expect(backendMock.mock.calls.map(([url]) => url)).toEqual([
            '/book/upload',
            '/book/upload/chunk', '/book/upload/chunk', '/book/upload/chunk',
            '/book/upload/complete',
            '/book/upload',
            '/book/upload',
        ]);
        const chunks = backendMock.mock.calls.slice(1, 4).map(([, request]) => request.body);
        const completion = backendMock.mock.calls[4][1].body;
        expect(chunks.map(body => body.get('chunk_index'))).toEqual(['0', '1', '2']);
        expect(chunks.map(body => body.get('upload_id'))).toEqual(Array(3).fill(completion.get('upload_id')));
        expect(stateAtComplete[0]).toContain('messages.uploadMerging');
        const rows = wrapper.findAll('.upload-row');
        expect(rows[0].text()).toContain('invalid file');
        expect(rows[1].text()).toContain('messages.uploadStatus.success');
        expect(rows[2].text()).toContain('messages.uploadFileError');
        expect(rows[3].text()).toContain('messages.uploadStatus.existing');
        expect(wrapper.get('[role="status"]').text()).toBe('messages.uploadBatchSummary');
        expect(pushMock).not.toHaveBeenCalled();
        wrapper.unmount();
    });

    it('shows a failed chunk on its row, then uploads the next file', async () => {
        const { wrapper, select, start } = mountUpload();
        backendMock
            .mockResolvedValueOnce({ err: 'params.chunk', msg: 'chunk too large' })
            .mockResolvedValueOnce({ err: 'ok', book_id: 55 });

        await select(makeFakeFile('big.epub', 9 * 1024 * 1024), makeFakeFile('small.epub'));
        await start().trigger('click');
        await flushPromises();

        expect(backendMock.mock.calls.map(([url]) => url)).toEqual(['/book/upload/chunk', '/book/upload']);
        expect(wrapper.text()).toContain('chunk too large');
        expect(wrapper.text()).toContain('messages.uploadStatus.success');
        wrapper.unmount();
    });

    it('uploads a large file directly when chunking is disabled', async () => {
        const { wrapper, select, start } = mountUpload({ chunk_enabled: false });
        backendMock.mockResolvedValue({ err: 'ok', book_id: 55 });

        await select(makeFakeFile('big.epub', 9 * 1024 * 1024));
        await start().trigger('click');
        await flushPromises();

        expect(backendMock).toHaveBeenCalledExactlyOnceWith('/book/upload', expect.objectContaining({ method: 'POST' }));
        wrapper.unmount();
    });
});
