// @vitest-environment happy-dom
import { flushPromises, mount, VueWrapper } from '@vue/test-utils';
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
}));
vi.mock('vue-i18n', () => ({
    useI18n: () => ({ t: (key: string, params?: Record<string, unknown>) => params ? `${key}:${JSON.stringify(params)}` : key }),
}));

import SendToDeviceDialog from '@/components/SendToDeviceDialog.vue';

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

const devicesResponse = {
    err: 'ok',
    devices: [
        { name: 'Living Kindle', type: 'kindle', mailbox: 'living@kindle.com', ip: '', port: 0, schema: 'http' },
        { name: 'Office Kindle', type: 'kindle', mailbox: 'office@kindle.com', ip: '', port: 0, schema: 'http' },
        { name: 'Boox', type: 'boox', ip: '192.168.1.20', port: 8085, schema: 'http', mailbox: '' },
    ],
    device_types: [
        { text: 'Kindle 邮箱推送', value: 'kindle', default_port: 0 },
        { text: 'BOOX', value: 'boox', default_port: 8085 },
    ],
};

const mounted: VueWrapper[] = [];

const mountDialog = () => {
    const wrapper = mount(SendToDeviceDialog, {
        attachTo: document.body,
        global: { plugins: [vuetify] },
        props: {
            modelValue: true,
            bookId: 1,
            bookTitle: '百年孤独',
            format: 'EPUB',
        },
    });
    mounted.push(wrapper);
    return wrapper;
};

const emitSelect = async (wrapper: VueWrapper, testId: string, value: unknown) => {
    const select = wrapper.findComponent(`[data-testid="${testId}"]`);
    expect(select.exists(), testId).toBe(true);
    select.vm.$emit('update:modelValue', value);
    await flushPromises();
};

const emitField = async (wrapper: VueWrapper, labelKey: string, value: string) => {
    const fields = [
        ...wrapper.findAllComponents({ name: 'VTextarea' }),
        ...wrapper.findAllComponents({ name: 'VTextField' }),
    ];
    const field = fields.find(item => String(item.props('label') || '').includes(labelKey));
    expect(field, labelKey).toBeTruthy();
    field!.vm.$emit('update:modelValue', value);
    await flushPromises();
};

const bodyElement = (testId: string) => document.body.querySelector(`[data-testid="${testId}"]`) as HTMLElement | null;

const clickBodyElement = async (testId: string) => {
    const element = bodyElement(testId);
    expect(element, testId).not.toBeNull();
    element!.click();
    await flushPromises();
};

describe('SendToDeviceDialog.vue', () => {
    beforeEach(() => {
        backend.mockReset();
        alert.mockReset();
    });

    afterEach(() => {
        while (mounted.length) mounted.pop()?.unmount();
        document.body.replaceChildren();
    });

    it('sends multiple saved devices plus manual emails and shows per-target results', async () => {
        backend.mockImplementation(async (path: string, options?: { method?: string; body?: string }) => {
            if (path === '/user/devices' && !options?.method) return devicesResponse;
            if (path === '/book/1/send_to_device' && options?.method === 'POST') {
                return {
                    err: 'partial',
                    msg: 'partial',
                    results: [
                        { target: 'living@kindle.com', status: 'queued', err: 'ok', msg: 'queued message' },
                        { target: 'office@kindle.com', status: 'queued', err: 'ok', msg: 'queued message' },
                        { target: 'broken@kindle.com', status: 'failed', err: 'upload.error', msg: 'smtp failed' },
                    ],
                };
            }
            throw new Error(`unexpected request: ${path}`);
        });

        const wrapper = mountDialog();
        await flushPromises();

        await emitSelect(wrapper, 'send-device-type', 'kindle');
        await emitSelect(wrapper, 'send-device-saved', ['saved-0', 'saved-1']);
        await emitField(wrapper, 'book.kindleMailbox', 'extra@kindle.com, broken@kindle.com\nliving@kindle.com');

        const submit = bodyElement('send-device-submit');
        expect(submit?.getAttribute('disabled')).toBeNull();
        await clickBodyElement('send-device-submit');

        const postCall = backend.mock.calls.find(call => call[0] === '/book/1/send_to_device');
        expect(postCall).toBeTruthy();
        expect(JSON.parse(postCall![1].body)).toEqual({
            device_type: 'kindle',
            mailboxes: ['living@kindle.com', 'office@kindle.com', 'extra@kindle.com', 'broken@kindle.com'],
        });

        const resultItems = document.body.querySelectorAll('[data-testid="send-device-result"]');
        expect(resultItems).toHaveLength(3);
        expect(resultItems[0].textContent).toContain('living@kindle.com');
        expect(resultItems[0].textContent).toContain('book.resultQueued');
        expect(resultItems[2].textContent).toContain('broken@kindle.com');
        expect(resultItems[2].textContent).toContain('smtp failed');
        expect(bodyElement('send-device-summary')?.textContent).toContain('book.sendToDevicePartialSummary');
        expect(wrapper.emitted('update:modelValue')).toBeUndefined();
    });

    it('keeps the non-Kindle single saved-device flow working', async () => {
        backend.mockImplementation(async (path: string, options?: { method?: string; body?: string }) => {
            if (path === '/user/devices' && !options?.method) return devicesResponse;
            if (path === '/book/1/send_to_device' && options?.method === 'POST') {
                return { err: 'ok', msg: 'ok' };
            }
            throw new Error(`unexpected request: ${path}`);
        });

        const wrapper = mountDialog();
        await flushPromises();
        await emitSelect(wrapper, 'send-device-type', 'boox');

        const ipField = wrapper.findAllComponents({ name: 'VTextField' })
            .find(item => String(item.props('label') || '').includes('book.deviceIP'));
        const portField = wrapper.findAllComponents({ name: 'VTextField' })
            .find(item => String(item.props('label') || '').includes('book.devicePort'));
        expect(ipField?.props('modelValue')).toBe('192.168.1.20');
        expect(portField?.props('modelValue')).toBe('8085');

        await clickBodyElement('send-device-submit');

        const postCall = backend.mock.calls.find(call => call[0] === '/book/1/send_to_device');
        expect(JSON.parse(postCall![1].body)).toEqual({
            device_type: 'boox',
            device_url: 'http://192.168.1.20:8085',
        });
        expect(alert).toHaveBeenCalledWith('success', expect.stringContaining('book.sendToDeviceSuccess'));
        expect(wrapper.emitted('update:modelValue')?.[0]).toEqual([false]);
    });

    it('shows a load error with retry and recovers', async () => {
        backend.mockRejectedValueOnce(new Error('network down'));
        backend.mockResolvedValueOnce(devicesResponse);

        const wrapper = mountDialog();
        await flushPromises();

        expect(bodyElement('send-device-load-error')?.textContent).toContain('network down');
        await clickBodyElement('send-device-retry');

        expect(bodyElement('send-device-load-error')).toBeNull();
        expect(wrapper.findComponent('[data-testid="send-device-type"]').exists()).toBe(true);
    });

    it('disables send when more than the allowed number of Kindle emails are entered', async () => {
        backend.mockResolvedValue(devicesResponse);
        const wrapper = mountDialog();
        await flushPromises();
        await emitSelect(wrapper, 'send-device-type', 'kindle');

        const emails = Array.from({ length: 21 }, (_, index) => `reader${index}@kindle.com`).join(',');
        await emitField(wrapper, 'book.kindleMailbox', emails);

        expect(bodyElement('send-device-submit')?.getAttribute('disabled')).not.toBeNull();
    });
});
