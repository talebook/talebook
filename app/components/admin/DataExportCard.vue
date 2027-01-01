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
import { useI18n } from 'vue-i18n';
import { withBasePath } from '@/utils/base-path';

const { t } = useI18n();

const selectedFormat = ref('xlsx');
const exporting = ref(false);
const error = ref('');

function exportUrl() {
    // 与插件里的 client 端请求保持一致：同源 + 部署子路径。
    return withBasePath('/api/admin/export?format=' + selectedFormat.value);
}

function downloadName(disposition) {
    const match = /filename="?([^";]+)"?/i.exec(disposition || '');
    return match ? match[1] : 'talebook-export';
}

function saveBlob(blob, filename) {
    const objectUrl = window.URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = objectUrl;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.URL.revokeObjectURL(objectUrl);
}

async function startExport() {
    error.value = '';
    exporting.value = true;
    try {
        const response = await fetch(exportUrl(), { credentials: 'include' });
        const contentType = response.headers.get('Content-Type') || '';
        // 权限或参数错误时后端返回 JSON 信封，而不是导出文件。
        if (!response.ok || contentType.includes('application/json')) {
            throw new Error('export failed');
        }
        saveBlob(await response.blob(), downloadName(response.headers.get('Content-Disposition')));
    } catch {
        error.value = t('adminExport.error');
    } finally {
        exporting.value = false;
    }
}
</script>
