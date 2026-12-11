<template>
    <iframe
        v-if="ready"
        ref="frame"
        @studio-request="request"
        :src="source"
        :title="t('studio.name')"
        allow="microphone"
        class="studio-document"
    />
</template>
<script setup lang="ts">
import { withBasePath } from '@/utils/base-path';
import { bookSummary } from '@/utils/book-summary';

const { t, locale } = useI18n();
const route = useRoute();
const config = useRuntimeConfig();
const frame = ref<HTMLIFrameElement>();
const { $backend } = useNuxtApp();
const ready = ref(false);
const initialHash = ref('');
function request(event: Event) {
    const { path, options, resolve, reject } = (event as CustomEvent).detail;
    $backend(path, options).then(
        (data) => {
            if (data.book && /^\/book\/\d+\/audios$/.test(path)) {
                resolve({ ...data, book: { ...data.book, summaryText: bookSummary(data.book.comments) } });
            } else {
                resolve(data);
            }
        },
        (error: unknown) => reject(error instanceof Error ? error : new Error(String(error))),
    );
}
const source = computed(() => {
    const args = new URLSearchParams({
        screen: route.path === '/audio-studio' ? 'workshop' : route.query.create === '1' ? 'setup' : 'editor',
        lang: locale.value,
    });
    if (/^[a-f0-9]{32}$/.test(String(route.query.project || ''))) args.set('project', String(route.query.project));
    if (route.query.create === '1') args.set('create', '1');
    if (route.params.bid) args.set('book', String(route.params.bid));
    return withBasePath('/studio/index.html', config.app.baseURL) + '?' + args + initialHash.value;
});
function navigate(event: MessageEvent) {
    if (event.origin !== location.origin || event.source !== frame.value?.contentWindow) return;
    const message = event.data;
    if (message?.type === 'studio-title' && typeof message.title === 'string') document.title = message.title;
    if (message?.type === 'studio-hash' && /^#(?:studio|editor)(?:\/roles\/\d+)?$/.test(message.hash)) {
        history.replaceState(history.state, '', location.pathname + location.search + message.hash);
    }
    if (message?.type !== 'studio-path' || typeof message.path !== 'string') return;
    const target = new URL(message.path, location.origin);
    if (target.origin === location.origin && /^\/(?:audio-studio(?:\/\d+)?|book\/\d+|audios)$/.test(target.pathname)) {
        void navigateTo(target.pathname + target.search);
    }
}
onMounted(() => {
    if (/^#(?:studio|editor)(?:\/(?:book|roles\/\d+))?$/.test(location.hash)) initialHash.value = location.hash;
    window.addEventListener('message', navigate);
    ready.value = true;
});
onBeforeUnmount(() => window.removeEventListener('message', navigate));
</script>
<style scoped>
.studio-document {
    position: fixed;
    inset: 0;
    width: 100%;
    height: 100dvh;
    border: 0;
    background: white;
}
</style>
