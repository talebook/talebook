<template>
    <ShareLanding :token="token" />
</template>

<script setup>
import { computed } from 'vue';
import { useRoute } from 'vue-router';
import ShareLanding from '~/components/ShareLanding.vue';

definePageMeta({
    layout: 'blank',
});

const route = useRoute();
const token = computed(() => {
    const value = route.params.token;
    return Array.isArray(value) ? (value[0] || '') : String(value || '');
});
</script>
