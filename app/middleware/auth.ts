import { useMainStore } from '@/stores/main';

export default defineNuxtRouteMiddleware(async (to) => {
    const store = useMainStore();
    if (!store.user.is_login) {
        try {
            await store.loadUserInfo();
        } catch {
            // The login screen is the safe fallback when the session check fails.
        }
    }
    if (!store.user.is_login) {
        // 保存完整目标地址，让独立登录页在登录后恢复查询参数和页面锚点。
        return navigateTo({ path: '/login', query: { next: to.fullPath } });
    }
});
