<template>
    <iframe
        v-if="ready"
        ref="frame"
        :src="source"
        :title="t('studio.name')"
        allow="microphone"
        class="studio-document"
        :class="{ 'studio-document--editor': editing }"
        @studio-request="request"
        @studio-view="changeView"
        @studio-progress="mountProgress"
    />
    <Teleport
        v-if="progressHost"
        :to="progressHost"
    >
        <v-progress-linear
            indeterminate
            rounded
            height="4"
            color="#303033"
            bg-color="#e4e4e7"
            :bg-opacity="1"
            :aria-label="progressHost.getAttribute('aria-label') || t('studio.name')"
        />
    </Teleport>
</template>
<script setup lang="ts">
import progressCss from 'vuetify/lib/components/VProgressLinear/VProgressLinear.css?inline';
import { withBasePath } from '@/utils/base-path';

const { t, locale } = useI18n();
const projectTitle = ref('');
useHead({ title: () => projectTitle.value || t('studio.name') });
const route = useRoute();
const store = useMainStore();
const config = useRuntimeConfig();
const frame = ref<HTMLIFrameElement>();
const editing = inject<Ref<boolean>>('studioEditing', () => ref(false), true);
const progressHost = shallowRef<HTMLElement | null>(null);
function mountProgress(event: Event) {
    const host = (event as CustomEvent<HTMLElement>).detail;
    const doc = frame.value?.contentDocument;
    if (!doc || host.ownerDocument !== doc) return;
    // Vuetify renders in the Nuxt app. The isolated studio document needs the same component CSS.
    if (!doc.getElementById('studio-progress-css')) {
        const style = doc.createElement('style');
        style.id = 'studio-progress-css';
        style.textContent = progressCss;
        doc.head.append(style);
    }
    progressHost.value = host;
}
function changeView(event: Event) {
    progressHost.value = null;
    editing.value = (event as CustomEvent).detail === 'editor';
}
const { $backend, $backend_stream } = useNuxtApp();
const ready = ref(false);
const initialHash = ref('');
function request(event: Event) {
    const { path, options, resolve, reject } = (event as CustomEvent).detail;
    if (options.stream) resolve($backend_stream(path, options));
    else $backend(path, options).then(resolve, reject);
}
const source = computed(() => {
    const args = new URLSearchParams({
        account: store.user.id || '',
        screen: route.query.create === '1' ? 'setup' : 'editor',
        lang: locale.value,
    });
    if (/^[a-f0-9]{32}$/.test(String(route.query.project || ''))) args.set('project', String(route.query.project));
    if (route.query.from === 'studio') args.set('from', 'studio');
    if (route.params.bid) args.set('book', String(route.params.bid));
    return withBasePath('/studio/index.html', config.app.baseURL) + '?' + args + initialHash.value;
});
function navigate(event: MessageEvent) {
    if (event.origin !== location.origin || event.source !== frame.value?.contentWindow) return;
    const message = event.data;
    if (message?.type === 'studio-title' && typeof message.title === 'string') projectTitle.value = message.title;
    if (message?.type === 'studio-hash' && /^#(?:studio|editor)(?:\/(?:roles\/\d+|tools\/[a-z]+(?:\/[a-z0-9]+)?))?$/.test(message.hash)) {
        history.replaceState(history.state, '', location.pathname + location.search + message.hash);
    }
    if (message?.type !== 'studio-path' || typeof message.path !== 'string') return;
    const target = new URL(message.path, location.origin);
    if (target.origin === location.origin && /^\/(?:audio-studio(?:\/\d+)?|book\/\d+|audios)$/.test(target.pathname)) {
        void navigateTo(target.pathname + target.search);
    }
}
onMounted(() => {
    if (/^#(?:studio|editor)(?:\/(?:book|roles\/\d+|tools\/[a-z]+(?:\/[a-z0-9]+)?))?$/.test(location.hash)) initialHash.value = location.hash;
    window.addEventListener('message', navigate);
    ready.value = true;
});
onBeforeUnmount(() => {
    window.removeEventListener('message', navigate);
    editing.value = false;
});
</script>
<style scoped>
.studio-document {
    display: block;
    width: 100%;
    height: calc(100dvh - var(--v-layout-top, 64px) - var(--v-layout-bottom, 0px) - 32px);
    border: 0;
    background: white;
}
.studio-document--editor {
    position: fixed;
    inset: 0;
    height: 100dvh;
}
</style>
