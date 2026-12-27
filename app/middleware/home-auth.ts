import { useMainStore } from '@/stores/main';

export default defineNuxtRouteMiddleware(async (to) => {
    const store = useMainStore();
    const { $backend } = useNuxtApp();
    try {
        // Let page requests handle the existing installation and invitation redirects.
        const info = await $backend('/user/info', { silent: true });
        store.login(info);
    } catch {
        // The index API still enforces the login requirement.
    }
    if (store.sys.main_page_require_login && !store.user.is_login) {
        store.openLoginPrompt({ requiredPath: to.path });
    }
});
