<template>
    <v-app :theme="store.theme">
        <a
            class="skip-link"
            href="#main-content"
        >{{ $t('accessibility.skipToContent') }}</a>
        <Loading />
        <template v-if="showNavigation && themeRuntimeReady">
            <ClientOnly>
                <component :is="dynamicHeader" />
                <AppPress />
            </ClientOnly>
        </template>
        <v-main
            id="main-content"
            v-show="themeRuntimeReady"
            tabindex="-1"
        >
            <v-container
                fluid
                :class="{ 'pa-0': fullscreen, 'has-library-footer': showNavigation }"
            >
                <slot />
                <template v-if="showNavigation && themeRuntimeReady">
                    <ClientOnly>
                        <component :is="dynamicFooter" />
                        <footer
                            v-if="externalFooter"
                            class="text-center pb-4"
                        >
                            <WapModeLink />
                        </footer>
                    </ClientOnly>
                </template>
            </v-container>

            <v-dialog
                v-model="store.alert.show"
                persistent
                :width="display.smAndDown.value ? '80%' : '50%'"
            >
                <v-card>
                    <v-toolbar
                        dark
                        color="primary"
                    >
                        <v-toolbar-title align-center />
                    </v-toolbar>
                    <v-card-text class="pt-12">
                        <v-alert
                            outlined
                            :model-value="store.alert.show"
                            :type="store.alert.type"
                        >
                            <span
                                class="alert-message"
                                style="white-space: pre-wrap"
                            >{{ store.alert.msg }}</span>
                            <a
                                v-if="store.alert.link"
                                class="alert-link"
                                :href="store.alert.link.href"
                                target="_blank"
                                rel="noopener noreferrer"
                                style="display: inline-block; margin-top: 8px"
                            >{{ store.alert.link.label }}</a>
                        </v-alert>
                    </v-card-text>
                    <v-card-actions v-if="store.alert.type!=='success' || store.alert.to">
                        <v-spacer />
                        <v-btn
                            v-if="store.alert.to"
                            color="primary"
                            @click="router.push(store.alert.to); store.closeAlert()"
                        >
                            {{ $t('messages.ok') }}
                        </v-btn>
                        <v-btn
                            v-else
                            color="primary"
                            @click="store.closeAlert()"
                        >
                            {{ $t('messages.dialogClose') }}
                        </v-btn>
                        <v-spacer />
                    </v-card-actions>
                </v-card>
            </v-dialog>
            <LoginPrompt />
        </v-main>
        <Upload v-if="showNavigation && !route.meta.hideUpload" />
        <AudiobookPlayer v-if="!fullscreen" />
    </v-app>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, watch } from 'vue';
import { useRouter, useRoute, useHead, useNuxtApp } from 'nuxt/app';
import { useThemeRuntime } from '@/composables/useThemeRuntime';
import { useMainStore } from '@/stores/main';
import { useDisplay } from 'vuetify';
import Loading from '@/components/Loading.vue';
import AudiobookPlayer from '@/components/AudiobookPlayer.vue';
import LoginPrompt from '@/components/LoginPrompt.vue';
import WapModeLink from '@/components/WapModeLink.vue';

const MESSAGE_REFRESH_INTERVAL = 10_000;

const props = defineProps({ fullscreen: Boolean });
const store = useMainStore();
const showNavigation = computed(() => store.nav && !props.fullscreen);
const nuxtApp = useNuxtApp();
const display = useDisplay();
const router = useRouter();
const route = useRoute();
const {
    dynamicFooter,
    dynamicHeader,
    externalFooter,
    ready: themeRuntimeReady,
} = useThemeRuntime();

useHead({
    title: computed(() => store.site_title),
    titleTemplate: computed(() => store.site_title_template),
});

let messageTimer;
let messageRequest;

async function refreshMessages() {
    if (!store.user.is_login || !store.nav || document.hidden || messageRequest) return;

    const request = new AbortController();
    messageRequest = request;
    const timeout = window.setTimeout(() => request.abort(), MESSAGE_REFRESH_INTERVAL);
    try {
        await nuxtApp.runWithContext(() => store.loadMessages({ silent: true, signal: request.signal }));
    } catch {
        // 保留当前消息，等下次刷新。
    } finally {
        window.clearTimeout(timeout);
        messageRequest = null;
    }
}

onMounted(() => {
    store.bootstrap();
    messageTimer = window.setInterval(refreshMessages, MESSAGE_REFRESH_INTERVAL);
    document.addEventListener('visibilitychange', refreshMessages);
});

onBeforeUnmount(() => {
    window.clearInterval(messageTimer);
    document.removeEventListener('visibilitychange', refreshMessages);
    messageRequest?.abort();
});

watch(() => store.authEpoch, refreshMessages);
watch(themeRuntimeReady, value => store.setLoading(!value), { immediate: true });
</script>

<style scoped>
.skip-link {
    position: fixed;
    top: 8px;
    left: 8px;
    z-index: 10000;
    padding: 10px 14px;
    border-radius: 6px;
    color: rgb(var(--v-theme-on-primary));
    background: rgb(var(--v-theme-primary));
    font-size: 14px;
    font-weight: 600;
    text-decoration: none;
    transform: translateY(-160%);
}
.skip-link:focus,
.skip-link:focus-visible {
    outline: 3px solid rgb(var(--v-theme-on-primary));
    outline-offset: 2px;
    transform: translateY(0);
}
@media (max-width: 400px) {
    .has-library-footer::after {
        /* Keep the footer links clear of the fixed upload button. */
        content: '';
        display: block;
        height: 64px;
    }
}
</style>
