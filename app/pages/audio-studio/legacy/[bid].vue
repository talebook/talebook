<template>
    <AudioJobsPage />
</template>

<script setup lang="ts">
definePageMeta({ middleware: 'studio-access', hideUpload: true, key: route => route.fullPath });
</script>
