<template>
    <DefaultLayout :fullscreen="editing">
        <slot />
    </DefaultLayout>
</template>

<script setup lang="ts">
import DefaultLayout from './default.vue';

useMainStore().setNavbar(true);
const editing = ref(false);
provide('studioEditing', editing);
provide('compactNavigation', true);
</script>
