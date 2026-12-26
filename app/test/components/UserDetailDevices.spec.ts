// @vitest-environment happy-dom
import { flushPromises, mount } from '@vue/test-utils';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const { backend, alert } = vi.hoisted(() => ({
    backend: vi.fn(),
    alert: vi.fn(),
}));

vi.mock('nuxt/app', () => ({
    useNuxtApp: () => ({ $backend: backend, $alert: alert }),
    useHead: vi.fn(),
}));
vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key: string) => key }) }));
vi.mock('@/stores/main', () => ({ useMainStore: () => ({ setNavbar: vi.fn() }) }));

import UserDetail from '@/pages/user/detail.vue';

const vuetify = createVuetify({ components, directives });
global.ResizeObserver = require('resize-observer-polyfill');

describe('user detail devices', () => {
    beforeEach(() => {
        backend.mockReset();
        alert.mockReset();
    });

    afterEach(() => {
        document.body.replaceChildren();
    });

    it('submits port 0 when adding a default_port=0 kindle device', async () => {
        backend.mockImplementation(async (path: string, options?: { method?: string; body?: string }) => {
            if (path === '/user/devices' && !options?.method) {
                return {
                    err: 'ok',
                    devices: [],
                    device_types: [
                        { text: 'Kindle', value: 'kindle', default_port: 0 },
                        { text: 'BOOX', value: 'boox', default_port: 8085 },
                    ],
                };
            }
            if (path === '/user/devices' && options?.method === 'POST') {
                return { err: 'ok', msg: 'saved' };
            }
            throw new Error(`unexpected request: ${path}`);
        });

        const wrapper = mount(UserDetail, {
            props: { section: 'devices' },
            global: { plugins: [vuetify], mocks: { $t: (key: string) => key } },
            attachTo: document.body,
        });
        await flushPromises();
        expect(backend).toHaveBeenCalledWith('/user/devices');

        const addButton = wrapper.findAll('button').find(button => button.text().includes('settings.add'));
        expect(addButton).toBeTruthy();
        await addButton!.trigger('click');
        await flushPromises();

        const saveButton = wrapper.findAll('button').find(button => button.text().includes('user.detail.save'));
        expect(saveButton).toBeTruthy();
        await saveButton!.trigger('click');
        await flushPromises();

        const saveCall = backend.mock.calls.find(call => call[1]?.method === 'POST');
        expect(saveCall).toBeTruthy();
        expect(JSON.parse(saveCall![1]!.body)).toEqual({
            devices: [{
                name: 'settings.defaultReaderName',
                type: 'kindle',
                ip: '',
                port: 0,
                schema: 'http',
                mailbox: '',
            }],
        });
        expect(alert).toHaveBeenCalledWith('success', 'saved');
        wrapper.unmount();
    });
});
