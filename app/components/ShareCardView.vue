<!-- Contains code adapted from PoxenStudio/MyBooks (https://github.com/PoxenStudio/mybooks). Copyright (c) 2025, PoxenStudio. Licensed under the BSD 2-Clause License; see LICENSE. -->
<template>
    <div class="share-card-view">
        <div
            v-if="generating"
            class="share-card-view__loading"
        >
            <v-progress-circular
                indeterminate
                color="primary"
                size="48"
            />
            <p class="mt-4 text-medium-emphasis">
                {{ t('share.shareCardGenerating') }}
            </p>
        </div>
        <div
            v-else-if="imageUrl"
            class="share-card-frame"
        >
            <img
                :src="imageUrl"
                :alt="alt"
            >
        </div>
        <div
            v-else
            class="share-card-view__empty text-medium-emphasis"
        >
            <v-icon size="40">
                mdi-card-text-outline
            </v-icon>
        </div>
    </div>
</template>

<script setup>
import { useI18n } from 'vue-i18n';

defineProps({
    imageUrl: { type: String, default: null },
    generating: { type: Boolean, default: false },
    alt: { type: String, default: '' },
});

const { t } = useI18n();
</script>

<style scoped>
.share-card-view {
    min-height: 200px;
    display: flex;
    align-items: center;
    justify-content: center;
    flex-direction: column;
}

.share-card-view__loading {
    display: flex;
    flex-direction: column;
    align-items: center;
}

.share-card-view__empty {
    display: flex;
    align-items: center;
    justify-content: center;
    width: 100%;
    min-height: 200px;
    border: 1px dashed rgba(var(--v-border-color), var(--v-border-opacity));
    border-radius: 16px;
}

.share-card-frame {
    display: inline-block;
    max-width: 100%;
    overflow: hidden;
    background: #0f0f12;
    border-radius: 24px;
    line-height: 0;
    box-shadow: 0 10px 28px rgba(15, 23, 42, .18);
}

.share-card-frame img {
    display: block;
    max-width: 100%;
    height: auto;
}
</style>
