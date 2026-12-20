import { describe, expect, it, vi } from 'vitest';
import { mount } from '@vue/test-utils';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';

const { backendMock, alertMock } = vi.hoisted(() => ({
    backendMock: vi.fn(),
    alertMock: vi.fn(),
}));

vi.mock('nuxt/app', () => ({
    useNuxtApp: () => ({ $backend: backendMock, $alert: alertMock }),
}));

vi.mock('vue-i18n', () => ({
    useI18n: () => ({
        t: (key: string) => key,
    }),
}));

const vuetify = createVuetify({ components, directives });
global.ResizeObserver = require('resize-observer-polyfill');
(globalThis as Record<string, unknown>).visualViewport = {
    addEventListener: () => {}, removeEventListener: () => {},
    width: 1024, height: 768, scale: 1, offsetLeft: 0, offsetTop: 0,
};

import KoboSetupCard from '@/components/KoboSetupCard.vue';

async function mountCard(response: Record<string, unknown>) {
    backendMock.mockReset();
    alertMock.mockReset();
    backendMock.mockResolvedValue(response);
    const wrapper = mount(KoboSetupCard, {
        global: { plugins: [vuetify] },
        attachTo: document.body,
    });
    await vi.waitFor(() => expect(backendMock).toHaveBeenCalledWith('/user/kobo'));
    await wrapper.vm.$nextTick();
    return wrapper;
}

describe('KoboSetupCard', () => {
    it('shows an existing endpoint with copy and reset actions', async () => {
        const writeText = vi.fn().mockResolvedValue(undefined);
        Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
        const wrapper = await mountCard({
            err: 'ok',
            enabled: true,
            token: 'tok',
            endpoint_path: '/kobo/tok',
            device_count: 2,
        });
        expect(wrapper.find('[data-testid="kobo-endpoint"]').text()).toBe(new URL('/kobo/tok', window.location.origin).href);
        expect(wrapper.text()).toContain('api_endpoint=' + new URL('/kobo/tok', window.location.origin).href);
        expect(wrapper.text()).toContain('kobo.deviceCount');
        await wrapper.find('[data-testid="kobo-copy"]').trigger('click');
        await vi.waitFor(() => expect(writeText).toHaveBeenCalledWith(new URL('/kobo/tok', window.location.origin).href));
        expect(alertMock).toHaveBeenCalledWith('success', 'kobo.copied');

        backendMock.mockResolvedValue({ err: 'ok' });
        await wrapper.find('[data-testid="kobo-reset"]').trigger('click');
        const confirm = await vi.waitFor(() => {
            const node = document.querySelector('[data-testid="kobo-reset-confirm"]');
            expect(node).toBeTruthy();
            return node;
        });
        (confirm as HTMLElement).click();
        await vi.waitFor(() => expect(backendMock).toHaveBeenCalledWith('/user/kobo', { method: 'DELETE' }));
        await vi.waitFor(() => expect(wrapper.find('[data-testid="kobo-generate"]').exists()).toBe(true));
        wrapper.unmount();
    });

    it('shows a retryable error when loading fails', async () => {
        backendMock.mockReset();
        backendMock.mockRejectedValueOnce(new Error('network'));
        const wrapper = mount(KoboSetupCard, {
            global: { plugins: [vuetify] },
            attachTo: document.body,
        });
        await vi.waitFor(() => expect(wrapper.find('[data-testid="kobo-load-error"]').exists()).toBe(true));
        expect(wrapper.find('[data-testid="kobo-load-error"]').text()).toContain('kobo.loadFailed');
        expect(wrapper.find('[data-testid="kobo-generate"]').exists()).toBe(false);
        backendMock.mockResolvedValue({ err: 'ok', enabled: true, token: null, endpoint_path: null, device_count: 0 });
        await wrapper.find('[data-testid="kobo-retry"]').trigger('click');
        await vi.waitFor(() => expect(wrapper.find('[data-testid="kobo-generate"]').exists()).toBe(true));
        expect(wrapper.find('[data-testid="kobo-load-error"]').exists()).toBe(false);
        wrapper.unmount();
    });

    it('generates an endpoint when none exists and respects the server toggle', async () => {
        const wrapper = await mountCard({ err: 'ok', enabled: true, token: null, endpoint_path: null, device_count: 0 });
        backendMock.mockResolvedValue({
            err: 'ok',
            enabled: true,
            token: 'newtok',
            endpoint_path: '/kobo/newtok',
            device_count: 0,
        });
        await wrapper.find('[data-testid="kobo-generate"]').trigger('click');
        await vi.waitFor(() => expect(backendMock).toHaveBeenCalledWith('/user/kobo', { method: 'POST', body: '{}' }));
        await wrapper.vm.$nextTick();
        expect(wrapper.find('[data-testid="kobo-endpoint"]').text()).toBe(new URL('/kobo/newtok', window.location.origin).href);
        wrapper.unmount();

        const disabled = await mountCard({ err: 'ok', enabled: false, token: null, endpoint_path: null, device_count: 0 });
        expect(disabled.text()).toContain('kobo.disabled');
        expect(disabled.find('[data-testid="kobo-generate"]').exists()).toBe(false);
        disabled.unmount();
    });
});
