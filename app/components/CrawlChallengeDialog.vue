<template>
    <v-dialog v-model="open" max-width="520" persistent>
        <v-card>
            <v-toolbar dark color="primary">
                <v-toolbar-title>{{ t('captcha.crawlDialogTitle') }}</v-toolbar-title>
            </v-toolbar>
            <v-card-text>
                <p class="mb-4">{{ t('captcha.crawlDialogMessage') }}</p>
                <CaptchaWidget scene="crawl" @verify="onVerify" @error="onError" />
                <v-alert v-if="errorMessage" type="error" variant="tonal" class="mt-4">{{ errorMessage }}</v-alert>
            </v-card-text>
        </v-card>
    </v-dialog>
</template>

<script setup>
import { ref, computed } from 'vue';
import { useI18n } from 'vue-i18n';
import { useNuxtApp } from 'nuxt/app';
import CaptchaWidget from './CaptchaWidget.vue';
import { appendCaptchaData } from '@/utils/captcha';
import { crawlChallengeState, resolveCrawlChallenge, closeCrawlChallenge } from '@/utils/crawl-challenge';

const { t } = useI18n();
const { $backend } = useNuxtApp();

const errorMessage = ref('');

const open = computed({
    get: () => crawlChallengeState.open,
    set: (value) => { if (!value) closeCrawlChallenge(); },
});

async function onVerify(data) {
    errorMessage.value = '';
    const body = new URLSearchParams();
    body.append('provider', data.provider);
    body.append('scene', 'crawl');
    appendCaptchaData(body, data);
    try {
        const rsp = await $backend('/captcha/verify', { method: 'POST', body });
        if (rsp && rsp.err === 'ok') {
            resolveCrawlChallenge();
            return;
        }
        errorMessage.value = (rsp && rsp.msg) || t('captcha.verifyFailed');
    } catch (e) {
        errorMessage.value = t('captcha.verifyFailed');
    }
}

function onError(msg) {
    if (msg) errorMessage.value = msg;
}
</script>
