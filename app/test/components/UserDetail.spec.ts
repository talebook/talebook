import { flushPromises, mount } from '@vue/test-utils';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';
import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('vue-i18n', () => ({
    useI18n: () => ({ t: (key: string) => key }),
}));

const { alertMock, backendMock, pushMock, setNavbarMock } = vi.hoisted(() => ({
    alertMock: vi.fn(),
    backendMock: vi.fn(),
    pushMock: vi.fn(),
    setNavbarMock: vi.fn(),
}));

vi.mock('nuxt/app', () => ({
    useNuxtApp: () => ({ $backend: backendMock, $alert: alertMock }),
    useHead: () => {},
}));

vi.mock('vue-router', () => ({
    useRouter: () => ({ push: pushMock }),
}));

vi.mock('@/stores/main', () => ({
    useMainStore: () => ({ setNavbar: setNavbarMock }),
}));

const vuetify = createVuetify({ components, directives });
global.ResizeObserver = require('resize-observer-polyfill');

import UserDetail from '@/pages/user/detail.vue';

type UserDetailVm = {
    user: {
        username?: string;
        email?: string;
        is_active?: boolean;
        avatar?: string;
        nickname?: string;
        password0?: string;
        password1?: string;
        password2?: string;
    };
    show_pass: boolean;
    save: () => Promise<boolean | void>;
};

function mountUserDetail() {
    backendMock.mockResolvedValueOnce({
        user: {
            username: 'reader',
            email: 'reader@example.com',
            is_active: true,
            avatar: '',
            nickname: 'Reader',
        },
    });
    return mount(UserDetail, {
        attachTo: document.body,
        props: { section: 'profile' },
        global: { plugins: [vuetify] },
    });
}

async function mountWithPasswordFields() {
    const wrapper = mountUserDetail();
    await flushPromises();
    const vm = wrapper.vm as unknown as UserDetailVm;
    vm.show_pass = true;
    await wrapper.vm.$nextTick();
    return { wrapper, vm };
}

describe('UserDetail.vue', () => {
    beforeEach(() => {
        alertMock.mockReset();
        backendMock.mockReset();
        pushMock.mockReset();
        setNavbarMock.mockReset();
    });

    it('allows submitting a legacy short current password with a valid new password', async () => {
        const { wrapper, vm } = await mountWithPasswordFields();
        backendMock.mockResolvedValueOnce({ err: 'ok' });
        vm.user.password0 = '1234';
        vm.user.password1 = 'newpass123';
        vm.user.password2 = 'newpass123';
        vm.user.nickname = 'Reader';

        await vm.save();
        await flushPromises();

        expect(backendMock).toHaveBeenLastCalledWith('/user/update', {
            method: 'POST',
            body: JSON.stringify({
                password0: '1234',
                password1: 'newpass123',
                password2: 'newpass123',
                nickname: 'Reader',
            }),
        });
        expect(pushMock).toHaveBeenCalledWith('/');
        wrapper.unmount();
    });

    it('still enforces the minimum length for the new password', async () => {
        const { wrapper, vm } = await mountWithPasswordFields();
        vm.user.password0 = '1234';
        vm.user.password1 = 'short12';
        vm.user.password2 = 'short12';

        const result = await vm.save();
        await flushPromises();

        expect(result).toBe(false);
        expect(backendMock).toHaveBeenCalledTimes(1);
        expect(wrapper.text()).toContain('user.detail.passwordMinLength');
        wrapper.unmount();
    });

    it('allows updating the nickname when all password fields are empty', async () => {
        const { wrapper, vm } = await mountWithPasswordFields();
        backendMock.mockResolvedValueOnce({ err: 'ok' });
        vm.user.password0 = '';
        vm.user.password1 = '';
        vm.user.password2 = '';
        vm.user.nickname = '新昵称';

        await vm.save();
        await flushPromises();

        expect(backendMock).toHaveBeenLastCalledWith('/user/update', {
            method: 'POST',
            body: JSON.stringify({
                password0: '',
                password1: '',
                password2: '',
                nickname: '新昵称',
            }),
        });
        expect(pushMock).toHaveBeenCalledWith('/');
        wrapper.unmount();
    });

    it('requires the current password when a new password is entered', async () => {
        const { wrapper, vm } = await mountWithPasswordFields();
        vm.user.password0 = '';
        vm.user.password1 = 'newpass123';
        vm.user.password2 = 'newpass123';

        const result = await vm.save();
        await flushPromises();

        expect(result).toBe(false);
        expect(backendMock).toHaveBeenCalledTimes(1);
        expect(wrapper.text()).toContain('user.detail.currentPasswordRequired');
        wrapper.unmount();
    });

    it('rejects a whitespace-only current password when a new password is entered', async () => {
        const { wrapper, vm } = await mountWithPasswordFields();
        vm.user.password0 = '   ';
        vm.user.password1 = 'newpass123';
        vm.user.password2 = 'newpass123';

        const result = await vm.save();
        await flushPromises();

        expect(result).toBe(false);
        expect(backendMock).toHaveBeenCalledTimes(1);
        expect(wrapper.text()).toContain('user.detail.currentPasswordRequired');
        wrapper.unmount();
    });
});
