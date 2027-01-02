import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils';
import { createI18n } from 'vue-i18n';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';
import { readFileSync } from 'node:fs';

import DataExportCard from '@/components/admin/DataExportCard.vue';
import { buildExportUrl, filenameFromDisposition } from '@/utils/admin-export';

const vuetify = createVuetify({ components, directives });
const zh = JSON.parse(readFileSync('i18n/locales/zh-CN.json', 'utf8'));
const i18n = createI18n({ legacy: false, locale: 'zh-CN', messages: { 'zh-CN': zh } });

const wrappers: VueWrapper[] = [];
const fetchMock = vi.fn();
const createObjectURL = vi.fn(() => 'blob:mock-export');
const revokeObjectURL = vi.fn();
let clickSpy: ReturnType<typeof vi.spyOn>;

function render() {
    const wrapper = mount(DataExportCard, {
        global: { plugins: [vuetify, i18n] },
    });
    wrappers.push(wrapper);
    return wrapper;
}

function response({ ok = true, status = 200, contentType = '', disposition = '', body = new Blob(['data']), json }: {
    ok?: boolean;
    status?: number;
    contentType?: string;
    disposition?: string;
    body?: Blob;
    json?: unknown;
} = {}) {
    return {
        ok,
        status,
        headers: {
            get(name: string) {
                const key = name.toLowerCase();
                if (key === 'content-type') return contentType;
                if (key === 'content-disposition') return disposition;
                return null;
            },
        },
        blob: () => Promise.resolve(body),
        json: () => Promise.resolve(json),
    };
}

beforeEach(() => {
    vi.stubGlobal('fetch', fetchMock);
    fetchMock.mockReset();
    createObjectURL.mockClear();
    revokeObjectURL.mockClear();
    Object.defineProperty(URL, 'createObjectURL', { value: createObjectURL, configurable: true, writable: true });
    Object.defineProperty(URL, 'revokeObjectURL', { value: revokeObjectURL, configurable: true, writable: true });
    clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
});

afterEach(() => {
    wrappers.forEach(wrapper => wrapper.unmount());
    wrappers.length = 0;
    clickSpy.mockRestore();
    vi.useRealTimers();
    vi.unstubAllGlobals();
});

describe('admin-export utils', () => {
    it('builds export urls with encoded format', () => {
        expect(buildExportUrl('xlsx')).toBe('/api/admin/export?format=xlsx');
        expect(buildExportUrl('csv')).toBe('/api/admin/export?format=csv');
    });

    it('extracts filename from content-disposition with fallback', () => {
        expect(filenameFromDisposition('attachment; filename="talebook-export-20260101-010203.xlsx"', 'fallback.xlsx'))
            .toBe('talebook-export-20260101-010203.xlsx');
        expect(filenameFromDisposition('attachment; filename=talebook-export.zip', 'fallback.zip'))
            .toBe('talebook-export.zip');
        expect(filenameFromDisposition(null, 'fallback.xlsx')).toBe('fallback.xlsx');
    });
});

describe('DataExportCard.vue', () => {
    it('renders the export entry with real i18n translations and format options', () => {
        const wrapper = render();
        expect(wrapper.text()).toContain('数据导出');
        expect(wrapper.text()).toContain('Excel (.xlsx)');
        expect(wrapper.text()).toContain('CSV (.zip)');
        expect(wrapper.text()).toContain('开始导出');
    });

    it('downloads xlsx blob without navigating away and resets loading state', async () => {
        let resolveFetch: (value: unknown) => void = () => {};
        fetchMock.mockReturnValue(new Promise(resolve => {
            resolveFetch = resolve;
        }));
        const wrapper = render();
        const button = wrapper.get('button');
        await button.trigger('click');
        expect(button.attributes('disabled')).toBeDefined();
        expect(wrapper.text()).toContain('正在导出，请稍候…');

        resolveFetch(response({
            contentType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            disposition: 'attachment; filename="talebook-export-20260101-010203.xlsx"',
        }));
        await flushPromises();

        expect(fetchMock).toHaveBeenCalledTimes(1);
        expect(fetchMock.mock.calls[0][0]).toBe('/api/admin/export?format=xlsx');
        expect(fetchMock.mock.calls[0][1]).toMatchObject({ credentials: 'include' });
        expect(createObjectURL).toHaveBeenCalledTimes(1);
        expect(clickSpy).toHaveBeenCalledTimes(1);
        expect(wrapper.text()).not.toContain('正在导出，请稍候…');
        expect(wrapper.find('[role="alert"]').exists()).toBe(false);
        expect(wrapper.get('button').attributes('disabled')).toBeUndefined();
    });

    it('uses the selected csv format', async () => {
        fetchMock.mockResolvedValue(response({
            contentType: 'application/zip',
            disposition: 'attachment; filename="talebook-export-20260101-010203.zip"',
        }));
        const wrapper = render();
        const radios = wrapper.findAll('input[type="radio"]');
        expect(radios.length).toBe(2);
        await radios[1].setValue(true);
        await wrapper.get('button').trigger('click');
        await flushPromises();
        expect(fetchMock.mock.calls[0][0]).toBe('/api/admin/export?format=csv');
        expect(createObjectURL).toHaveBeenCalledTimes(1);
    });

    it('shows server error message when backend returns json error envelope and allows retry', async () => {
        fetchMock.mockResolvedValue(response({
            contentType: 'application/json; charset=utf-8',
            json: { err: 'export.failed', msg: '导出失败，请稍后重试' },
        }));
        const wrapper = render();
        await wrapper.get('button').trigger('click');
        await flushPromises();
        expect(createObjectURL).not.toHaveBeenCalled();
        expect(clickSpy).not.toHaveBeenCalled();
        expect(wrapper.get('[role="alert"]').text()).toContain('导出失败，请稍后重试');
        expect(wrapper.get('button').attributes('disabled')).toBeUndefined();
        expect(wrapper.text()).not.toContain('正在导出，请稍候…');
    });

    it('shows localized error when request fails and does not download', async () => {
        fetchMock.mockRejectedValue(new Error('network down'));
        const wrapper = render();
        await wrapper.get('button').trigger('click');
        await flushPromises();
        expect(createObjectURL).not.toHaveBeenCalled();
        expect(wrapper.get('[role="alert"]').text()).toContain('导出失败，请重试。');
        expect(wrapper.get('button').attributes('disabled')).toBeUndefined();
    });

    it('shows elapsed seconds while exporting and stops timer afterwards', async () => {
        vi.useFakeTimers();
        let resolveResponse: (value: unknown) => void = () => {};
        fetchMock.mockImplementation(() => new Promise(resolve => { resolveResponse = resolve; }));
        const wrapper = render();
        await wrapper.get('button').trigger('click');
        expect(wrapper.text()).toContain('正在导出，请稍候…');
        expect(wrapper.text()).toContain('已用时 0 秒');
        await vi.advanceTimersByTimeAsync(2000);
        expect(wrapper.text()).toContain('已用时 2 秒');
        resolveResponse(response({ contentType: 'application/zip', disposition: 'attachment; filename="talebook-export.zip"' }));
        await flushPromises();
        expect(wrapper.text()).not.toContain('正在导出，请稍候…');
        expect(clickSpy).toHaveBeenCalledTimes(1);
    });
});
