import { useMainStore } from '@/stores/main';

// 主动打开的登录浮窗随页面离开而关闭。
export default defineNuxtRouteMiddleware((to, from) => {
    const store = useMainStore();
    if (store.loginPrompt.show && to.path !== from.path) {
        store.closeLoginPrompt();
    }
});
