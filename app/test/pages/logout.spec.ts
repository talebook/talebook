import { flushPromises, mount } from '@vue/test-utils';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { backend, storeState } = vi.hoisted(() => {
    const state = {
        user: { is_login: true, is_admin: true },
        sys: { ai_assistant_enabled: true },
        setNavbar: vi.fn(),
        loadUserInfo: vi.fn(),
        logout: vi.fn(() => {
            state.user.is_login = false;
            state.user.is_admin = false;
        }),
    };
    return { backend: vi.fn(), storeState: state };
});

vi.mock('nuxt/app', () => ({
    useNuxtApp: () => ({ $backend: backend }),
    useHead: vi.fn(),
}));
vi.mock('@/stores/main', () => ({ useMainStore: () => storeState }));
vi.mock('vue-i18n', () => ({ useI18n: () => ({ t: (key: string) => key }) }));

import LogoutPage from '@/pages/logout.vue';

const vuetify = createVuetify({ components, directives });

describe('logout.vue', () => {
    beforeEach(() => {
        backend.mockReset();
        storeState.logout.mockClear();
        storeState.setNavbar.mockClear();
        storeState.user.is_login = true;
        storeState.user.is_admin = true;
    });

    it('signs out through the API and resets the local user state', async () => {
        backend.mockResolvedValue({ err: 'ok', msg: 'logged out' });
        const wrapper = mount(LogoutPage, { global: { plugins: [vuetify] } });
        await flushPromises();

        expect(backend).toHaveBeenCalledWith('/user/sign_out');
        expect(storeState.logout).toHaveBeenCalledTimes(1);
        expect(storeState.user.is_login).toBe(false);
        expect(storeState.user.is_admin).toBe(false);
        expect(wrapper.text()).toContain('logged out');
        wrapper.unmount();
    });

    it('keeps the local state intact when the sign-out request fails', async () => {
        backend.mockRejectedValue(new Error('offline'));
        const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});
        const wrapper = mount(LogoutPage, { global: { plugins: [vuetify] } });
        await flushPromises();

        expect(backend).toHaveBeenCalledWith('/user/sign_out');
        expect(storeState.logout).not.toHaveBeenCalled();
        expect(storeState.user.is_login).toBe(true);
        consoleError.mockRestore();
        wrapper.unmount();
    });
});
