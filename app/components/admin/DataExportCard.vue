<template>
    <section
        class="pa-2"
        :aria-label="t('adminExport.title')"
    >
        <h3 class="text-h6 mb-3">
            {{ t('adminExport.title') }}
        </h3>
        <p class="mb-3">
            {{ t('adminExport.description') }}
        </p>
        <div class="d-flex flex-wrap ga-3 mb-3">
            <v-radio-group
                v-model="selectedFormat"
                density="compact"
                hide-details
            >
                <v-radio
                    value="xlsx"
                >
                    {{ t('adminExport.formatXlsx') }}
                </v-radio>
                <v-radio
                    value="csv"
                >
                    {{ t('adminExport.formatCsv') }}
                </v-radio>
            </v-radio-group>
            <v-btn
                color="primary"
                :loading="exporting"
                :disabled="exporting"
                @click="startExport"
            >
                {{ t('adminExport.start') }}
            </v-btn>
        </div>
        <p
            v-if="exporting"
            class="text-body-2"
        >
            {{ t('adminExport.exporting') }}
        </p>
        <v-alert
            v-if="error"
            type="error"
            variant="tonal"
            class="mb-3"
            role="alert"
        >
            {{ error }}
        </v-alert>
    </section>
</template>

<script setup>
import { ref } from 'vue';

const selectedFormat = ref('xlsx');
const exporting = ref(false);
const error = ref('');

function exportUrl() {
    const config = useRuntimeConfig();
    const base = (config.public.api_url || '').replace(/\/$/, '');
    return base + '/api/admin/export?format=' + selectedFormat.value;
}

function startExport() {
    error.value = '';
    exporting.value = true;
    window.location.assign(exportUrl());
}
</script>
