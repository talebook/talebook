<template><AudiobookStudioSurface /></template>
<script setup lang="ts">
definePageMeta({ middleware: 'studio-access', hideUpload: true, layout: 'studio', key: (route) => route.fullPath.split('#')[0] });
</script>
