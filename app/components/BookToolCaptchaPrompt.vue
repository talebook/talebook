<template>
    <v-alert
        type="warning"
        variant="tonal"
        density="compact"
        role="alert"
    >
        {{ t('captcha.pleaseComplete') }}
        <div class="mt-2">
            <v-btn
                :href="href"
                target="_blank"
                rel="noopener noreferrer"
                append-icon="mdi-open-in-new"
                variant="tonal"
            >
                {{ t('captcha.title') }}
            </v-btn>
        </div>
    </v-alert>
</template>

<script setup lang="ts">
import { useI18n } from 'vue-i18n';

defineProps<{ href: string }>();
const { t } = useI18n();
</script>
