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
                    :label="t('adminExport.formatXlsx')"
                />
                <v-radio
                    value="csv"
                    :label="t('adminExport.formatCsv')"
                />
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
            role="status"
            aria-live="polite"
        >
            {{ t('adminExport.exporting') }}
            {{ t('adminExport.elapsed', { seconds: elapsed }) }}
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
import { onBeforeUnmount, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { buildExportUrl, filenameFromDisposition, triggerBlobDownload } from '@/utils/admin-export';

const { t } = useI18n();

const selectedFormat = ref('xlsx');
const exporting = ref(false);
const error = ref('');
const elapsed = ref(0);
let timer = null;

function stopTimer() {
    if (timer) {
        clearInterval(timer);
        timer = null;
    }
}

async function startExport() {
    if (exporting.value) return;
    error.value = '';
    elapsed.value = 0;
    exporting.value = true;
    timer = setInterval(() => {
        elapsed.value += 1;
    }, 1000);
    try {
        const rsp = await fetch(buildExportUrl(selectedFormat.value), { credentials: 'include' });
        const contentType = rsp.headers.get('Content-Type') || '';
        if (!rsp.ok) {
            throw new Error('HTTP ' + rsp.status);
        }
        if (contentType.includes('application/json')) {
            // 失败时后端以 HTTP 200 + JSON {err, msg} 返回错误信封。
            const data = await rsp.json().catch(() => null);
            error.value = (data && data.msg) || t('adminExport.error');
            return;
        }
        const blob = await rsp.blob();
        const fallback = selectedFormat.value === 'xlsx' ? 'talebook-export.xlsx' : 'talebook-export.zip';
        triggerBlobDownload(blob, filenameFromDisposition(rsp.headers.get('Content-Disposition'), fallback));
    } catch {
        error.value = t('adminExport.error');
    } finally {
        stopTimer();
        exporting.value = false;
    }
}

onBeforeUnmount(stopTimer);
</script>
