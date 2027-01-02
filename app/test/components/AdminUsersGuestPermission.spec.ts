import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount, VueWrapper } from '@vue/test-utils';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';

vi.mock('vue-i18n', () => ({
    useI18n: () => ({ t: (key: string) => key }),
}));

const { alertMock, backendMock, storeState } = vi.hoisted(() => ({
    alertMock: vi.fn(),
    backendMock: vi.fn(),
    storeState: {
        setNavbar: vi.fn(),
    },
}));

vi.mock('nuxt/app', () => ({
    useNuxtApp: () => ({ $backend: backendMock, $alert: alertMock }),
    useHead: () => {},
}));

vi.mock('@/stores/main', () => ({
    useMainStore: () => storeState,
}));

const vuetify = createVuetify({ components, directives });
global.ResizeObserver = require('resize-observer-polyfill');

import AdminUsersPage from '@/pages/admin/users.vue';

const mounted: VueWrapper[] = [];

function mountPage() {
    const wrapper = mount(AdminUsersPage, {
        attachTo: document.body,
        global: {
            plugins: [vuetify],
            stubs: {
                VDialog: { template: '<div class="dialog-stub"><slot /></div>' },
            },
        },
    });
    mounted.push(wrapper);
    return wrapper;
}

function backendWithGuestPush(enabled: boolean) {
    backendMock.mockImplementation((url: string) => {
        if (url.startsWith('/admin/users')) {
            return Promise.resolve({ err: 'ok', users: { items: [], total: 0 } });
        }
        if (url === '/admin/settings') {
            return Promise.resolve({
                err: 'ok',
                settings: {
                    ALLOW_GUEST_READ: true,
                    ALLOW_GUEST_DOWNLOAD: true,
                    ALLOW_GUEST_PUSH: enabled,
                    ALLOW_GUEST_UPLOAD: false,
                    DEFAULT_USER_PERMISSION: '',
                },
            });
        }
        return Promise.resolve({ err: 'ok' });
    });
}

function guestPushCheckbox(wrapper: VueWrapper) {
    const control = wrapper
        .findAll('.v-selection-control')
        .find(item => item.text().includes('admin.users.label.allowGuestPush'));
    expect(control).toBeTruthy();
    return control!.find('input[type="checkbox"]');
}

beforeEach(() => {
    alertMock.mockReset();
    backendMock.mockReset();
    storeState.setNavbar.mockReset();
});

afterEach(() => {
    while (mounted.length) mounted.pop()!.unmount();
    document.body.innerHTML = '';
});

describe('AdminUsers guest permission dialog', () => {
    it('keeps guest push unchecked by default from backend settings', async () => {
        backendWithGuestPush(false);
        const wrapper = mountPage();
        await flushPromises();

        expect(backendMock).toHaveBeenCalledWith('/admin/settings');
        expect(guestPushCheckbox(wrapper).element.checked).toBe(false);
    });

    it('reflects an enabled guest push setting', async () => {
        backendWithGuestPush(true);
        const wrapper = mountPage();
        await flushPromises();

        expect(guestPushCheckbox(wrapper).element.checked).toBe(true);
    });
});
