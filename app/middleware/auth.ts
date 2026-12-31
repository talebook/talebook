import { useMainStore } from '@/stores/main';
import { loginLocation } from '@/utils/login-redirect';

export default defineNuxtRouteMiddleware(async (to) => {
    const store = useMainStore();
    if (!store.user.is_login) {
        try {
            await store.loadUserInfo();
        } catch {
            // Continue to sign-in when the session cannot be confirmed.
        }
    }
    if (!store.user.is_login) {
        return navigateTo(loginLocation(to.fullPath));
    }
});
