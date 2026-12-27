import { computed, ref, type Ref } from 'vue';
import { useNuxtApp } from 'nuxt/app';
import { withBasePath } from '@/utils/base-path';
import { bookToolUrl } from '@/utils/book-tools';

export function useBookToolPreview(pluginKey: string, bookId: Ref<number | null>) {
    const { $backend } = useNuxtApp();
    const captchaBookId = ref<number | null>(null);
    const verificationUrl = computed(() => {
        if (!bookId.value || captchaBookId.value !== bookId.value) return null;
        return withBasePath(`/book/${bookId.value}/verify?scene=read`);
    });

    function resetVerification() {
        captchaBookId.value = null;
    }

    async function requestPreview(params?: Record<string, unknown>) {
        const requestedBookId = bookId.value;
        resetVerification();
        const response = await $backend(bookToolUrl(pluginKey, 'preview'), {
            method: 'POST',
            body: JSON.stringify({ book_id: requestedBookId, params }),
            structuredForbiddenErrors: ['captcha.required', 'user.activation_required', 'user.no_permission'],
        });
        if (response.err === 'captcha.required') captchaBookId.value = requestedBookId;
        return response;
    }

    return { requestPreview, resetVerification, verificationUrl };
}
