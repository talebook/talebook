// @vitest-environment nuxt
import { createPinia, setActivePinia } from 'pinia';
import { beforeEach, describe, expect, it } from 'vitest';
import { useMainStore } from '~/stores/main';

describe('main store bootstrap state', () => {
    beforeEach(() => {
        setActivePinia(createPinia());
    });

    it.each(['not_installed', 'not_invited'])(
        'preserves safe defaults when user info returns %s',
        (err) => {
            const store = useMainStore();

            store.login({ err });

            expect(store.sys).toMatchObject({
                footer_extra_html: '',
                friends: [],
                show_network_library: true,
            });
            expect(store.user).toMatchObject({
                is_admin: false,
                is_login: false,
            });
        },
    );

    it('still accepts a complete user info response', () => {
        const store = useMainStore();
        const sys = { title: 'My TaleBook', friends: [] };
        const user = { is_admin: true, is_login: true };

        store.login({ err: 'ok', sys, user });

        expect(store.sys).toEqual(sys);
        expect(store.user).toEqual(user);
    });
});

describe('main store login prompt', () => {
    beforeEach(() => {
        setActivePinia(createPinia());
    });

    it('opens over the current page and hides page alerts while it is shown', () => {
        const store = useMainStore();
        store.setAlert({ type: 'error', msg: 'earlier', to: null });

        store.openLoginPrompt();
        store.setAlert({ type: 'error', msg: '请先登录', to: null });

        expect(store.loginPrompt.show).toBe(true);
        expect(store.alert.show).toBe(false);
    });

    it('closes the prompt without reloading the page when dismissed', () => {
        const store = useMainStore();
        store.openLoginPrompt();

        store.closeLoginPrompt();
        expect(store.loginPrompt.show).toBe(false);
        expect(store.authEpoch).toBe(0);
    });

    it('closes the prompt and advances the auth epoch after signing in', () => {
        const store = useMainStore();
        store.openLoginPrompt();

        store.completeLogin();

        expect(store.loginPrompt.show).toBe(false);
        expect(store.authEpoch).toBe(1);
        store.setAlert({ type: 'error', msg: 'after login', to: null });
        expect(store.alert.show).toBe(true);
    });
});

describe('main store logout', () => {
    beforeEach(() => {
        setActivePinia(createPinia());
    });

    it('resets the local login state so the assistant entry is hidden', () => {
        const store = useMainStore();
        store.login({
            err: 'ok',
            sys: { ai_assistant_enabled: true },
            user: { id: '1', is_admin: true, is_login: true, nickname: 'reader' },
        });
        expect(store.user.is_login).toBe(true);

        store.logout();

        expect(store.user.is_login).toBe(false);
        expect(store.user.is_admin).toBe(false);
        expect(store.user.id).toBe('');
        expect(store.user.nickname).toBe('');
    });
});
