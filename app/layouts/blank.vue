<template>
    <v-app :theme="store.theme">
        <Loading />
        <v-main v-show="themeRuntimeReady">
            <slot />
            <CrawlChallengeDialog />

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
    </v-app>
</template>

<script setup>
import CrawlChallengeDialog from '@/components/CrawlChallengeDialog.vue';
import { useMainStore } from '@/stores/main';
import { useThemeRuntime } from '@/composables/useThemeRuntime';
import { useDisplay } from 'vuetify';
import LoginPrompt from '@/components/LoginPrompt.vue';

const store = useMainStore();
const display = useDisplay();
const router = useRouter();
const { ready: themeRuntimeReady } = useThemeRuntime();

useHead({
    title: computed(() => store.site_title),
    titleTemplate: computed(() => store.site_title_template),
});

watch(themeRuntimeReady, value => store.setLoading(!value), { immediate: true });
</script>
