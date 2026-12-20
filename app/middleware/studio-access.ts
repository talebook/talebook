import { useMainStore } from '@/stores/main';

export default defineNuxtRouteMiddleware(async () => {
    const store = useMainStore();
    const response = await store.loadUserInfo();
    if (!response?.user?.can_use_audio_studio) {
        return navigateTo('/library/audios', { replace: true });
    }
});
