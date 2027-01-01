import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';

vi.mock('vue-i18n', () => ({
    useI18n: () => ({ t: (key: string) => key }),
}));

import DataExportCard from '@/components/admin/DataExportCard.vue';

const vuetify = createVuetify({ components, directives });

function mountCard() {
    return mount(DataExportCard, {
        global: { plugins: [vuetify] },
    });
}

function stubDownloadEnvironment() {
    const createObjectURL = vi.fn(() => 'blob:talebook-export');
    const revokeObjectURL = vi.fn();
    Object.assign(window.URL, { createObjectURL, revokeObjectURL });
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    return { createObjectURL, revokeObjectURL, click };
}

describe('DataExportCard.vue', () => {
    beforeEach(() => {
        vi.restoreAllMocks();
    });

    it('renders the export entry with format options', () => {
        const wrapper = mountCard();
        expect(wrapper.text()).toContain('adminExport.title');
        expect(wrapper.text()).toContain('adminExport.formatXlsx');
        expect(wrapper.text()).toContain('adminExport.formatCsv');
        expect(wrapper.text()).toContain('adminExport.start');
    });

    it('downloads the export file with the server provided filename', async () => {
        const { click } = stubDownloadEnvironment();
        const blob = new Blob(['xlsx']);
        const fetchMock = vi.fn().mockResolvedValue({
            ok: true,
            headers: new Headers({
                'Content-Type': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                'Content-Disposition': 'attachment; filename="talebook-export-20270101-000000.xlsx"',
            }),
            blob: async () => blob,
        });
        vi.stubGlobal('fetch', fetchMock);

        const wrapper = mountCard();
        await wrapper.get('button').trigger('click');
        await flushPromises();

        expect(fetchMock).toHaveBeenCalledTimes(1);
        expect(fetchMock.mock.calls[0][0]).toBe('/api/admin/export?format=xlsx');
        expect(click).toHaveBeenCalledTimes(1);
        expect(wrapper.text()).not.toContain('adminExport.error');
    });

    it('shows an error when the backend rejects the export', async () => {
        stubDownloadEnvironment();
        const fetchMock = vi.fn().mockResolvedValue({
            ok: true,
            headers: new Headers({ 'Content-Type': 'application/json' }),
            blob: async () => new Blob(['{"err":"permission.not_admin"}']),
        });
        vi.stubGlobal('fetch', fetchMock);

        const wrapper = mountCard();
        await wrapper.get('button').trigger('click');
        await flushPromises();

        expect(wrapper.text()).toContain('adminExport.error');
    });
});
