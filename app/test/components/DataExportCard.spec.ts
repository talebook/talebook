import { describe, expect, it } from 'vitest';
import { mount } from '@vue/test-utils';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';

import DataExportCard from '@/components/admin/DataExportCard.vue';

const vuetify = createVuetify({ components, directives });

describe('DataExportCard.vue', () => {
    it('renders the export entry with format options', () => {
        const wrapper = mount(DataExportCard, {
            global: {
                plugins: [vuetify],
                config: { globalProperties: { t: (key: string) => key } },
            },
        });
        expect(wrapper.text()).toContain('adminExport.title');
        expect(wrapper.text()).toContain('adminExport.formatXlsx');
        expect(wrapper.text()).toContain('adminExport.formatCsv');
        expect(wrapper.text()).toContain('adminExport.start');
    });
});
