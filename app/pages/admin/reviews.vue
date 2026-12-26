<template>
    <div>
        <BookReviewModeration />
    </div>
</template>

<script setup>
import { useI18n } from 'vue-i18n';
import BookReviewModeration from '@/components/admin/BookReviewModeration.vue';

const { t } = useI18n();

useHead(() => ({ title: t('admin.reviews.title') }));
</script>
