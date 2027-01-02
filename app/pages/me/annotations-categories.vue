<template>
    <div>
        <RoutePageToolbar :description="t('annotations.categoryBrowse.description')" />
        <AnnotationCategoryBrowser />
    </div>
</template>

<script setup>
import AnnotationCategoryBrowser from '@/components/AnnotationCategoryBrowser.vue';
import RoutePageToolbar from '@/components/RoutePageToolbar.vue';
import { useI18n } from 'vue-i18n';

const { t } = useI18n();
</script>
