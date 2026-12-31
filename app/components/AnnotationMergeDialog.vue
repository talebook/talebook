<template>
    <v-dialog
        :model-value="modelValue"
        max-width="980"
        scrollable
        persistent
        @update:model-value="handleVisible"
    >
        <v-card class="annotation-merge-card">
            <v-card-title class="annotation-merge-header d-flex align-start ga-3 px-5 pt-5">
                <v-avatar
                    color="primary"
                    variant="tonal"
                    size="42"
                    class="mt-1"
                >
                    <v-icon>mdi-comment-text-multiple-outline</v-icon>
                </v-avatar>
                <div class="flex-grow-1 min-width-0">
                    <div class="text-h6 font-weight-bold">
                        {{ t('annotationMerge.title') }}
                    </div>
                    <div class="text-body-2 text-medium-emphasis">
                        {{ bookTitle }}
                    </div>
                    <div class="text-caption text-medium-emphasis">
                        {{ t('annotationMerge.subtitle') }}
                    </div>
                </div>
                <v-btn
                    icon="mdi-close"
                    variant="text"
                    size="small"
                    :aria-label="t('annotationMerge.close')"
                    data-testid="annotation-merge-close"
                    @click="close"
                />
            </v-card-title>

            <v-tabs
                v-model="activeTab"
                color="primary"
                density="compact"
                class="px-4"
            >
                <v-tab
                    value="generate"
                    data-testid="annotation-merge-tab-generate"
                >
                    {{ t('annotationMerge.tabs.generate') }}
                </v-tab>
                <v-tab
                    value="bottles"
                    data-testid="annotation-merge-tab-bottles"
                >
                    {{ t('annotationMerge.tabs.bottles') }}
                </v-tab>
                <v-tab
                    value="runs"
                    data-testid="annotation-merge-tab-runs"
                >
                    {{ t('annotationMerge.tabs.runs') }}
                </v-tab>
            </v-tabs>
            <v-divider />

            <v-card-text class="annotation-merge-body px-5 py-4">
                <v-alert
                    v-if="feedback"
                    :type="feedback.type"
                    variant="tonal"
                    density="compact"
                    closable
                    class="mb-4"
                    data-testid="annotation-merge-feedback"
                    @click:close="feedback = null"
                >
                    {{ feedback.message }}
                </v-alert>

                <div v-if="activeTab === 'generate'">
                    <v-alert
                        v-if="sources && mergeEnabled === false"
                        type="warning"
                        variant="tonal"
                        density="compact"
                        class="mb-4"
                        data-testid="annotation-merge-disabled"
                    >
                        {{ t('annotationMerge.disabled') }}
                    </v-alert>
                    <v-alert
                        v-if="sourcesLoaded && !hasEpub"
                        type="warning"
                        variant="tonal"
                        density="compact"
                        class="mb-4"
                        data-testid="annotation-merge-no-epub"
                    >
                        {{ t('annotationMerge.noEpub') }}
                    </v-alert>
                    <v-alert
                        v-if="originBookId && originBookId !== bookId"
                        type="info"
                        variant="tonal"
                        density="compact"
                        class="mb-4"
                        data-testid="annotation-merge-origin-hint"
                    >
                        {{ t('annotationMerge.originBookHint', { id: originBookId }) }}
                    </v-alert>

                    <div
                        v-if="sourcesLoading && !sources"
                        class="annotation-merge-loading"
                        data-testid="annotation-merge-sources-loading"
                    >
                        <v-progress-circular
                            indeterminate
                            size="26"
                            color="primary"
                        />
                        <span>{{ t('annotationMerge.sourcesLoading') }}</span>
                    </div>

                    <template v-else-if="sources">
                        <div class="text-subtitle-2 mb-2">
                            {{ t('annotationMerge.sourcesTitle') }}
                        </div>
                        <div class="annotation-merge-stats">
                            <div class="annotation-merge-stat">
                                <div class="annotation-merge-stat__label">
                                    {{ t('annotationMerge.countsAll') }}
                                </div>
                                <div class="annotation-merge-stat__value">
                                    {{ counts.all }}
                                </div>
                            </div>
                            <div class="annotation-merge-stat">
                                <div class="annotation-merge-stat__label">
                                    {{ t('annotationMerge.countsSelf') }}
                                </div>
                                <div class="annotation-merge-stat__value">
                                    {{ counts.self }}
                                </div>
                            </div>
                            <div class="annotation-merge-stat">
                                <div class="annotation-merge-stat__label">
                                    {{ t('annotationMerge.countsUsers') }}
                                </div>
                                <div class="annotation-merge-stat__value">
                                    {{ counts.users }}
                                </div>
                            </div>
                            <div class="annotation-merge-stat">
                                <div class="annotation-merge-stat__label">
                                    {{ t('annotationMerge.bottlesLabel') }}
                                </div>
                                <div class="annotation-merge-stat__value">
                                    {{ bottles.length }}
                                </div>
                            </div>
                        </div>

                        <div
                            v-if="typeItems.length"
                            class="d-flex flex-wrap align-center ga-2 mt-3"
                            data-testid="annotation-merge-types"
                        >
                            <span class="text-caption text-medium-emphasis">
                                {{ t('annotationMerge.typeSummary') }}:
                            </span>
                            <v-chip
                                v-for="item in typeItems"
                                :key="item.type"
                                size="small"
                                variant="tonal"
                                color="primary"
                            >
                                {{ item.label }} {{ item.count }}
                            </v-chip>
                        </div>

                        <div
                            v-if="readerItems.length"
                            class="annotation-merge-readers mt-4"
                            data-testid="annotation-merge-readers-summary"
                        >
                            <div class="text-caption text-medium-emphasis mb-1">
                                {{ t('annotationMerge.readersTitle') }}
                            </div>
                            <div class="d-flex flex-wrap ga-2">
                                <v-chip
                                    v-for="reader in readerItems"
                                    :key="reader.reader_id"
                                    size="small"
                                    variant="outlined"
                                >
                                    {{ readerLabel(reader) }}
                                </v-chip>
                            </div>
                        </div>

                        <v-divider class="my-4" />

                        <div class="text-subtitle-2 mb-1">
                            {{ t('annotationMerge.scopeLabel') }}
                        </div>
                        <v-radio-group
                            v-model="scope"
                            inline
                            hide-details
                            class="annotation-merge-radio-group"
                            data-testid="annotation-merge-scope-group"
                        >
                            <v-radio
                                value="self"
                                :label="t('annotationMerge.scopeSelf')"
                                data-testid="annotation-merge-scope-self"
                            />
                            <v-radio
                                value="all"
                                :label="t('annotationMerge.scopeAll')"
                                data-testid="annotation-merge-scope-all"
                            />
                            <v-radio
                                value="users"
                                :label="t('annotationMerge.scopeUsers')"
                                data-testid="annotation-merge-scope-users"
                            />
                        </v-radio-group>
                        <div class="text-caption text-medium-emphasis mb-3">
                            {{ scopeHint }}
                        </div>

                        <v-select
                            v-if="scope === 'users'"
                            v-model="selectedReaders"
                            :items="readerOptions"
                            item-title="title"
                            item-value="value"
                            :label="t('annotationMerge.readersLabel')"
                            :placeholder="t('annotationMerge.readersPlaceholder')"
                            multiple
                            chips
                            closable-chips
                            variant="outlined"
                            density="compact"
                            hide-details="auto"
                            class="mb-3"
                            data-testid="annotation-merge-readers"
                        />

                        <div class="annotation-merge-preview mt-4">
                            <div class="d-flex align-center ga-2 mb-2">
                                <div class="text-subtitle-2">
                                    {{ t('annotationMerge.previewTitle') }}
                                </div>
                                <v-chip
                                    size="x-small"
                                    variant="tonal"
                                >
                                    {{ previewAnnotations.length }}
                                </v-chip>
                            </div>
                            <div
                                v-if="previewAnnotations.length === 0"
                                class="text-body-2 text-medium-emphasis"
                            >
                                {{ t('annotationMerge.previewEmpty') }}
                            </div>
                            <div
                                v-else
                                class="annotation-merge-preview__list"
                            >
                                <div
                                    v-for="item in previewAnnotations"
                                    :key="item.id"
                                    class="annotation-merge-preview__item"
                                >
                                    <div class="d-flex flex-wrap align-center ga-2 mb-1">
                                        <span class="font-weight-medium">{{ item.author }}</span>
                                        <v-chip
                                            size="x-small"
                                            variant="tonal"
                                            color="primary"
                                        >
                                            {{ typeLabel(item.type) }}
                                        </v-chip>
                                        <v-chip
                                            v-if="item.is_private"
                                            size="x-small"
                                            variant="tonal"
                                            color="warning"
                                        >
                                            {{ t('annotationMerge.previewPrivate') }}
                                        </v-chip>
                                        <span
                                            v-if="item.chapter"
                                            class="text-caption text-medium-emphasis"
                                        >
                                            {{ item.chapter }}
                                        </span>
                                    </div>
                                    <div
                                        v-if="item.quote_preview"
                                        class="text-body-2 annotation-merge-quote"
                                    >
                                        “{{ item.quote_preview }}”
                                    </div>
                                    <div
                                        v-if="item.content_preview"
                                        class="text-body-2 text-medium-emphasis"
                                    >
                                        {{ item.content_preview }}
                                    </div>
                                </div>
                            </div>
                            <div
                                v-if="annotations.length > previewAnnotations.length"
                                class="text-caption text-medium-emphasis mt-1"
                            >
                                {{ t('annotationMerge.previewLimited', { count: previewAnnotations.length }) }}
                            </div>
                            <v-alert
                                v-if="selectionIncludesPrivate"
                                type="warning"
                                variant="tonal"
                                density="compact"
                                class="mt-3"
                                data-testid="annotation-merge-private-notice"
                            >
                                {{ t('annotationMerge.privateDerivedNotice') }}
                            </v-alert>
                        </div>

                        <v-divider class="my-4" />

                        <div class="text-subtitle-2 mb-1">
                            {{ t('annotationMerge.modeLabel') }}
                        </div>
                        <v-radio-group
                            v-model="mode"
                            inline
                            hide-details
                            class="annotation-merge-radio-group"
                            data-testid="annotation-merge-mode-group"
                        >
                            <v-radio
                                value="overwrite"
                                :label="t('annotationMerge.modeOverwrite')"
                                data-testid="annotation-merge-mode-overwrite"
                            />
                            <v-radio
                                value="append"
                                :label="t('annotationMerge.modeAppend')"
                                data-testid="annotation-merge-mode-append"
                            />
                        </v-radio-group>
                        <div class="text-caption text-medium-emphasis mb-3">
                            {{ modeHint }}
                        </div>

                        <div class="annotation-merge-switch-row">
                            <v-switch
                                v-model="writeProfiles"
                                color="primary"
                                hide-details
                                density="compact"
                                :label="t('annotationMerge.writeProfilesLabel')"
                                data-testid="annotation-merge-write-profiles"
                            />
                            <div class="text-caption text-medium-emphasis">
                                {{ t('annotationMerge.writeProfilesHint') }}
                            </div>
                        </div>

                        <v-divider class="my-4" />

                        <div class="text-subtitle-2 mb-2">
                            {{ t('annotationMerge.bottlesLabel') }}
                        </div>
                        <v-select
                            v-model="bottleMode"
                            :items="bottleModeOptions"
                            item-title="title"
                            item-value="value"
                            :label="t('annotationMerge.bottleModeLabel')"
                            variant="outlined"
                            density="compact"
                            hide-details="auto"
                            class="mb-2"
                            data-testid="annotation-merge-bottle-mode"
                        />
                        <div class="text-caption text-medium-emphasis mb-3">
                            {{ t('annotationMerge.bottleModeHint') }}
                        </div>

                        <template v-if="bottleMode !== 'keep'">
                            <div
                                v-if="bottles.length === 0"
                                class="text-body-2 text-medium-emphasis mb-3"
                                data-testid="annotation-merge-bottles-empty"
                            >
                                {{ t('annotationMerge.bottlesEmpty') }}
                            </div>
                            <template v-else>
                                <v-select
                                    v-model="selectedBottleIds"
                                    :items="bottleOptions"
                                    item-title="title"
                                    item-value="value"
                                    :label="t('annotationMerge.bottlesSelectLabel')"
                                    multiple
                                    chips
                                    closable-chips
                                    variant="outlined"
                                    density="compact"
                                    hide-details="auto"
                                    class="mb-1"
                                    data-testid="annotation-merge-bottle-ids"
                                />
                                <div class="text-caption text-medium-emphasis mb-3">
                                    {{ t('annotationMerge.bottlesSelectHint') }}
                                </div>
                            </template>
                        </template>

                        <v-alert
                            v-if="needsConfirmation"
                            type="warning"
                            variant="tonal"
                            class="mt-4"
                            data-testid="annotation-merge-needs-confirmation"
                        >
                            <div class="font-weight-bold mb-1">
                                {{ t('annotationMerge.needsConfirmTitle') }}
                            </div>
                            <div>{{ needsConfirmationMessage }}</div>
                            <div class="mt-3">
                                <v-btn
                                    color="warning"
                                    variant="flat"
                                    size="small"
                                    data-testid="annotation-merge-confirm-unlocated"
                                    @click="submit(true)"
                                >
                                    {{ t('annotationMerge.needsConfirmButton') }}
                                </v-btn>
                            </div>
                        </v-alert>

                        <div
                            v-if="currentRun && isRunActive(currentRun)"
                            class="annotation-merge-progress mt-4"
                            data-testid="annotation-merge-progress"
                        >
                            <div class="d-flex flex-wrap align-center justify-space-between ga-2 mb-2">
                                <div class="text-body-2 font-weight-medium">
                                    {{ t('annotationMerge.currentRun') }} #{{ currentRun.id }}
                                </div>
                                <v-btn
                                    size="small"
                                    variant="tonal"
                                    color="error"
                                    :disabled="!currentRun.can_cancel"
                                    data-testid="annotation-merge-cancel-run"
                                    @click="cancelRun(currentRun)"
                                >
                                    {{ t('annotationMerge.cancelRun') }}
                                </v-btn>
                            </div>
                            <v-progress-linear
                                :model-value="runPercent(currentRun)"
                                color="primary"
                                height="6"
                                rounded
                            />
                            <div class="text-caption text-medium-emphasis mt-1">
                                {{ progressLabel(currentRun) }}
                            </div>
                        </div>

                        <div
                            v-if="selectionIncludesPrivate"
                            class="text-caption text-warning mt-4"
                            data-testid="annotation-merge-private-submit-hint"
                        >
                            {{ t('annotationMerge.privateDerivedSubmitHint') }}
                        </div>

                        <div class="d-flex flex-wrap align-center justify-end ga-2 mt-6">
                            <span
                                v-if="!hasSelection && !sourcesLoading"
                                class="text-caption text-medium-emphasis mr-auto"
                                data-testid="annotation-merge-no-selection"
                            >
                                {{ t('annotationMerge.noSelection') }}
                            </span>
                            <span
                                v-else-if="submitting"
                                class="text-caption text-medium-emphasis mr-auto"
                            >
                                {{ t('annotationMerge.generatingHint') }}
                            </span>
                            <v-btn
                                variant="text"
                                :disabled="submitting"
                                data-testid="annotation-merge-cancel-button"
                                @click="close"
                            >
                                {{ t('annotationMerge.close') }}
                            </v-btn>
                            <v-btn
                                color="primary"
                                variant="flat"
                                :loading="submitting"
                                :disabled="!canSubmit"
                                data-testid="annotation-merge-submit"
                                @click="submit(Boolean(needsConfirmation))"
                            >
                                {{ needsConfirmation ? t('annotationMerge.submitConfirm') : t('annotationMerge.submit') }}
                            </v-btn>
                        </div>
                    </template>

                    <v-alert
                        v-else
                        type="error"
                        variant="tonal"
                        density="compact"
                        data-testid="annotation-merge-sources-error"
                    >
                        {{ t('annotationMerge.requestFailed') }}
                    </v-alert>
                </div>

                <div v-else-if="activeTab === 'bottles'">
                    <div class="d-flex align-start justify-space-between flex-wrap ga-2 mb-2">
                        <div>
                            <div class="text-subtitle-2">
                                {{ t('annotationMerge.bottlesTitle') }}
                            </div>
                            <div class="text-caption text-medium-emphasis">
                                {{ t('annotationMerge.bottlesIntro') }}
                            </div>
                        </div>
                        <v-btn
                            variant="text"
                            prepend-icon="mdi-refresh"
                            :loading="sourcesLoading"
                            data-testid="annotation-merge-bottles-refresh"
                            @click="loadSources"
                        >
                            {{ t('annotationMerge.refresh') }}
                        </v-btn>
                    </div>

                    <v-alert
                        type="info"
                        variant="tonal"
                        density="compact"
                        class="mb-4"
                    >
                        {{ t('annotationMerge.bottleRollbackHint') }}
                    </v-alert>

                    <v-card
                        variant="outlined"
                        class="annotation-merge-bottle-form pa-4 mb-4"
                    >
                        <div class="text-subtitle-2 mb-3">
                            {{ editingBottleId ? t('annotationMerge.bottleEditTitle') : t('annotationMerge.bottleAddTitle') }}
                        </div>
                        <v-textarea
                            v-model="bottleForm.message"
                            :label="t('annotationMerge.bottleMessage')"
                            :placeholder="t('annotationMerge.bottleMessagePlaceholder')"
                            :maxlength="bottleMaxLength"
                            :counter="bottleMaxLength"
                            rows="3"
                            auto-grow
                            variant="outlined"
                            density="comfortable"
                            data-testid="annotation-merge-bottle-message"
                        />
                        <div class="text-caption text-medium-emphasis mb-2">
                            {{ t('annotationMerge.bottleLimitHint', { count: bottleMaxLength }) }}
                        </div>
                        <v-row dense>
                            <v-col
                                cols="12"
                                sm="6"
                            >
                                <v-text-field
                                    v-model="bottleForm.nickname"
                                    :label="t('annotationMerge.bottleNickname')"
                                    :placeholder="t('annotationMerge.bottleNicknamePlaceholder')"
                                    maxlength="100"
                                    variant="outlined"
                                    density="compact"
                                    hide-details="auto"
                                    data-testid="annotation-merge-bottle-nickname"
                                />
                            </v-col>
                            <v-col
                                cols="12"
                                sm="6"
                            >
                                <v-text-field
                                    v-model="bottleForm.address"
                                    :label="t('annotationMerge.bottleAddress')"
                                    :placeholder="t('annotationMerge.bottleAddressPlaceholder')"
                                    maxlength="200"
                                    variant="outlined"
                                    density="compact"
                                    hide-details="auto"
                                    data-testid="annotation-merge-bottle-address"
                                />
                            </v-col>
                        </v-row>
                        <div class="d-flex flex-wrap align-center justify-end ga-2 mt-3">
                            <v-btn
                                v-if="editingBottleId"
                                variant="text"
                                data-testid="annotation-merge-bottle-cancel-edit"
                                @click="cancelBottleEdit"
                            >
                                {{ t('annotationMerge.bottleCancelEdit') }}
                            </v-btn>
                            <v-btn
                                color="primary"
                                variant="flat"
                                :loading="bottleSaving"
                                data-testid="annotation-merge-bottle-save"
                                @click="saveBottle"
                            >
                                {{ editingBottleId ? t('annotationMerge.bottleSave') : t('annotationMerge.bottleAdd') }}
                            </v-btn>
                        </div>
                    </v-card>

                    <div
                        v-if="bottles.length === 0"
                        class="text-body-2 text-medium-emphasis"
                        data-testid="annotation-merge-bottles-empty-list"
                    >
                        {{ t('annotationMerge.bottleEmpty') }}
                    </div>
                    <div
                        v-else
                        class="annotation-merge-bottle-list"
                        data-testid="annotation-merge-bottle-list"
                    >
                        <v-card
                            v-for="bottle in bottles"
                            :key="bottle.id"
                            variant="outlined"
                            class="pa-3 mb-3"
                            :data-testid="`annotation-merge-bottle-${bottle.id}`"
                        >
                            <div class="d-flex align-start ga-2">
                                <div class="flex-grow-1 min-width-0">
                                    <div class="text-body-1 annotation-merge-bottle-message">
                                        {{ bottle.message }}
                                    </div>
                                    <div class="text-caption text-medium-emphasis mt-1">
                                        {{ bottle.nickname || '—' }}
                                        <span v-if="bottle.address"> · {{ bottle.address }}</span>
                                        <span> · {{ bottle.created_at }}</span>
                                    </div>
                                </div>
                                <v-btn
                                    icon="mdi-pencil"
                                    size="small"
                                    variant="text"
                                    :aria-label="t('annotationMerge.bottleEdit')"
                                    :disabled="bottleSaving"
                                    :data-testid="`annotation-merge-bottle-edit-${bottle.id}`"
                                    @click="startBottleEdit(bottle)"
                                />
                                <v-btn
                                    icon="mdi-delete-outline"
                                    size="small"
                                    variant="text"
                                    color="error"
                                    :aria-label="t('annotationMerge.bottleDelete')"
                                    :loading="bottleDeletingId === bottle.id"
                                    :disabled="bottleSaving"
                                    :data-testid="`annotation-merge-bottle-delete-${bottle.id}`"
                                    @click="removeBottle(bottle)"
                                />
                            </div>
                        </v-card>
                    </div>
                </div>

                <div v-else>
                    <div class="d-flex align-center justify-space-between flex-wrap ga-2 mb-3">
                        <div>
                            <div class="text-subtitle-2">
                                {{ t('annotationMerge.runsTitle') }}
                            </div>
                            <div class="text-caption text-medium-emphasis">
                                {{ bookTitle }}
                            </div>
                        </div>
                        <v-btn
                            variant="text"
                            prepend-icon="mdi-refresh"
                            :loading="runsLoading"
                            data-testid="annotation-merge-runs-refresh"
                            @click="loadRuns"
                        >
                            {{ t('annotationMerge.refresh') }}
                        </v-btn>
                    </div>

                    <div
                        v-if="runsLoading && runs.length === 0"
                        class="d-flex align-center ga-2 text-medium-emphasis"
                    >
                        <v-progress-circular
                            indeterminate
                            size="22"
                        />
                        <span>{{ t('annotationMerge.runsLoading') }}</span>
                    </div>
                    <div
                        v-else-if="runs.length === 0"
                        class="text-body-2 text-medium-emphasis"
                        data-testid="annotation-merge-runs-empty"
                    >
                        {{ t('annotationMerge.runsEmpty') }}
                    </div>
                    <div
                        v-else
                        class="annotation-merge-run-list"
                        data-testid="annotation-merge-runs-list"
                    >
                        <v-card
                            v-for="run in runs"
                            :key="run.id"
                            variant="outlined"
                            class="pa-4 mb-3"
                            :data-testid="`annotation-merge-run-${run.id}`"
                        >
                            <div class="d-flex flex-wrap align-center ga-2 mb-2">
                                <v-chip
                                    size="small"
                                    :color="statusColor(run.status)"
                                    variant="tonal"
                                    :data-testid="`annotation-merge-run-status-${run.id}`"
                                >
                                    {{ statusLabel(run.status) }}
                                </v-chip>
                                <span class="font-weight-medium">#{{ run.id }}</span>
                                <span class="text-caption text-medium-emphasis">
                                    {{ t('annotationMerge.runCreatedAt', { time: run.created_at || '' }) }}
                                </span>
                                <v-chip
                                    v-if="run.scope"
                                    size="x-small"
                                    variant="outlined"
                                >
                                    {{ scopeLabel(run.scope) }}
                                </v-chip>
                                <v-chip
                                    v-if="run.mode"
                                    size="x-small"
                                    variant="outlined"
                                >
                                    {{ modeLabel(run.mode) }}
                                </v-chip>
                            </div>

                            <div
                                v-if="isRunActive(run)"
                                class="mb-3"
                            >
                                <v-progress-linear
                                    :model-value="runPercent(run)"
                                    color="primary"
                                    height="6"
                                    rounded
                                />
                                <div class="text-caption text-medium-emphasis mt-1">
                                    {{ progressLabel(run) }}
                                </div>
                            </div>

                            <div
                                v-if="runStats(run).length"
                                class="d-flex flex-wrap ga-2 mb-2"
                            >
                                <v-chip
                                    v-for="item in runStats(run)"
                                    :key="item.key"
                                    size="x-small"
                                    variant="tonal"
                                >
                                    {{ item.label }}: {{ item.value }}
                                </v-chip>
                            </div>

                            <v-alert
                                v-if="run.error_message"
                                :type="run.status === 'needs_confirmation' ? 'warning' : 'error'"
                                variant="tonal"
                                density="compact"
                                class="mb-2"
                                :data-testid="`annotation-merge-run-error-${run.id}`"
                            >
                                <div class="font-weight-medium">
                                    {{ run.error_message }}
                                </div>
                                <div
                                    v-if="run.error_code"
                                    class="text-caption"
                                >
                                    {{ run.error_code }}
                                </div>
                            </v-alert>

                            <details
                                v-if="runReportUnlocated(run).length"
                                class="annotation-merge-report mb-3"
                                :data-testid="`annotation-merge-run-report-${run.id}`"
                            >
                                <summary class="cursor-pointer">
                                    {{ t('annotationMerge.runReportTitle', { count: runReportUnlocated(run).length }) }}
                                </summary>
                                <ul class="mt-2">
                                    <li
                                        v-for="item in runReportUnlocated(run).slice(0, 20)"
                                        :key="item.key || item.id"
                                        class="text-body-2"
                                    >
                                        <span class="font-weight-medium">{{ typeLabel(item.type) }}</span>
                                        <span v-if="item.chapter"> · {{ t('annotationMerge.chapterLabel') }}: {{ item.chapter }}</span>
                                        <span v-if="item.quoteText"> · {{ t('annotationMerge.quoteLabel') }}: {{ item.quoteText }}</span>
                                        <span v-if="item.reason"> · {{ reasonLabel(item.reason) }}</span>
                                    </li>
                                </ul>
                                <div
                                    v-if="runReportUnlocated(run).length > 20"
                                    class="text-caption text-medium-emphasis mt-1"
                                >
                                    {{ t('annotationMerge.runReportMore', { count: runReportUnlocated(run).length - 20 }) }}
                                </div>
                            </details>

                            <div
                                v-if="expandedRunId === run.id"
                                class="annotation-merge-events mb-3"
                                :data-testid="`annotation-merge-run-events-${run.id}`"
                            >
                                <div class="text-caption text-medium-emphasis mb-1">
                                    {{ t('annotationMerge.runEvents') }}
                                </div>
                                <div
                                    v-for="event in runEvents[run.id] || []"
                                    :key="event.id"
                                    class="annotation-merge-event text-body-2"
                                >
                                    <span class="text-medium-emphasis">{{ event.created_at }}</span>
                                    <span class="font-weight-medium"> · {{ eventLabel(event.event) }}</span>
                                    <span v-if="event.message"> — {{ event.message }}</span>
                                </div>
                            </div>

                            <v-alert
                                v-if="rollbackTargetId === run.id"
                                type="warning"
                                variant="tonal"
                                density="comfortable"
                                class="mb-3"
                                data-testid="annotation-merge-rollback-confirm-box"
                            >
                                <div class="mb-2">
                                    {{ t('annotationMerge.rollbackConfirmMessage', { id: run.output_book_id }) }}
                                </div>
                                <div class="d-flex flex-wrap ga-2">
                                    <v-btn
                                        color="warning"
                                        variant="flat"
                                        size="small"
                                        :loading="rollingBackId === run.id"
                                        data-testid="annotation-merge-rollback-confirm"
                                        @click="confirmRollback(run)"
                                    >
                                        {{ t('annotationMerge.rollbackConfirm') }}
                                    </v-btn>
                                    <v-btn
                                        variant="text"
                                        size="small"
                                        :disabled="rollingBackId === run.id"
                                        @click="rollbackTargetId = null"
                                    >
                                        {{ t('annotationMerge.cancel') }}
                                    </v-btn>
                                </div>
                            </v-alert>

                            <div class="d-flex flex-wrap align-center ga-2">
                                <v-btn
                                    v-if="run.can_cancel"
                                    size="small"
                                    variant="tonal"
                                    color="error"
                                    :loading="cancellingId === run.id"
                                    :data-testid="`annotation-merge-run-cancel-${run.id}`"
                                    @click="cancelRun(run)"
                                >
                                    {{ t('annotationMerge.cancelRun') }}
                                </v-btn>
                                <v-btn
                                    v-if="run.can_rollback"
                                    size="small"
                                    variant="tonal"
                                    color="error"
                                    :disabled="rollingBackId === run.id"
                                    :data-testid="`annotation-merge-run-rollback-${run.id}`"
                                    @click="rollbackTargetId = run.id"
                                >
                                    {{ t('annotationMerge.rollbackRun') }}
                                </v-btn>
                                <v-btn
                                    v-if="run.output_book_id && run.status === 'succeeded'"
                                    size="small"
                                    variant="text"
                                    color="primary"
                                    :to="`/book/${run.output_book_id}`"
                                    :data-testid="`annotation-merge-run-open-${run.id}`"
                                >
                                    {{ t('annotationMerge.openBook') }}
                                </v-btn>
                                <v-btn
                                    size="small"
                                    variant="text"
                                    :data-testid="`annotation-merge-run-events-toggle-${run.id}`"
                                    @click="toggleRunEvents(run)"
                                >
                                    {{ expandedRunId === run.id ? t('annotationMerge.hideEvents') : t('annotationMerge.runEvents') }}
                                </v-btn>
                            </div>
                        </v-card>
                    </div>
                </div>
            </v-card-text>
        </v-card>
    </v-dialog>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';

const props = defineProps({
    modelValue: {
        type: Boolean,
        default: false,
    },
    book: {
        type: Object,
        default: () => ({}),
    },
    backend: {
        type: Function,
        default: null,
    },
});

const emit = defineEmits(['update:modelValue', 'created']);
const { t } = useI18n();
const backend = props.backend || useNuxtApp().$backend;

const activeTab = ref('generate');
const sources = ref(null);
const runs = ref([]);
const runEvents = ref({});
const sourcesLoading = ref(false);
const runsLoading = ref(false);
const submitting = ref(false);
const feedback = ref(null);
const needsConfirmation = ref(null);
const currentRun = ref(null);
const expandedRunId = ref(null);
const scope = ref('self');
const selectedReaders = ref([]);
const mode = ref('overwrite');
const writeProfiles = ref(true);
const bottleMode = ref('keep');
const selectedBottleIds = ref([]);
const bottleSelectionInitialized = ref(false);
const editingBottleId = ref(null);
const bottleForm = ref({ message: '', nickname: '', address: '' });
const bottleSaving = ref(false);
const bottleDeletingId = ref(null);
const rollbackTargetId = ref(null);
const rollingBackId = ref(null);
const cancellingId = ref(null);

let pollTimer = null;

const bookId = computed(() => Number(props.book?.id || 0));
const bookTitle = computed(() => props.book?.title || t('annotationMerge.bookFallback'));
const sourcesLoaded = computed(() => Boolean(sources.value));
const mergeEnabled = computed(() => sources.value?.enabled !== false);
const hasEpub = computed(() => {
    if (sources.value?.book && typeof sources.value.book.has_epub === 'boolean') {
        return sources.value.book.has_epub;
    }
    if (Array.isArray(sources.value?.book?.formats)) {
        return sources.value.book.formats.some(fmt => String(fmt).toUpperCase() === 'EPUB');
    }
    return (props.book?.files || []).some(file => String(file?.format || '').toUpperCase() === 'EPUB');
});
const originBookId = computed(() => Number(sources.value?.origin_book_id || bookId.value || 0));
const counts = computed(() => ({
    all: Number(sources.value?.counts?.all || 0),
    self: Number(sources.value?.counts?.self || 0),
    users: Number(sources.value?.counts?.users || 0),
    by_type: sources.value?.counts?.by_type || {},
}));
const bottles = computed(() => sources.value?.bottles || []);
const annotations = computed(() => sources.value?.annotations || []);
const previewAnnotations = computed(() => annotations.value.slice(0, 6));
const currentUserId = computed(() => Number(sources.value?.current_user_id || 0));
const bottleMaxLength = computed(() => Number(sources.value?.limits?.bottle_message_max_length || 500));

const allowedTypes = ['highlight', 'note', 'chapter_comment', 'book_comment'];
const typeKeys = {
    highlight: 'typeHighlight',
    note: 'typeNote',
    chapter_comment: 'typeChapterComment',
    book_comment: 'typeBookComment',
};
const typeItems = computed(() => allowedTypes
    .map(type => ({
        type,
        label: typeLabel(type),
        count: Number(counts.value.by_type[type] || 0),
    }))
    .filter(item => item.count > 0));

const readerItems = computed(() => (sources.value?.readers || [])
    .filter(reader => reader.reader_id === currentUserId.value || Number(reader.public_count || 0) > 0));

const readerOptions = computed(() => readerItems.value
    .filter(reader => Number(reader.public_count || 0) > 0)
    .map(reader => ({
        value: reader.reader_id,
        title: readerLabel(reader),
    })));

const bottleModeOptions = computed(() => [
    { value: 'keep', title: t('annotationMerge.bottleModeKeep') },
    { value: 'overwrite', title: t('annotationMerge.bottleModeOverwrite') },
    { value: 'append', title: t('annotationMerge.bottleModeAppend') },
]);

const bottleOptions = computed(() => bottles.value.map(bottle => ({
    value: bottle.id,
    title: `#${bottle.id} · ${bottle.nickname || '—'} · ${bottle.message}`,
})));

const scopeHint = computed(() => {
    if (scope.value === 'all') return t('annotationMerge.scopeAllHint');
    if (scope.value === 'users') return t('annotationMerge.scopeUsersHint');
    return t('annotationMerge.scopeSelfHint');
});
const modeHint = computed(() => (
    mode.value === 'append' ? t('annotationMerge.modeAppendHint') : t('annotationMerge.modeOverwriteHint')
));
const selectedReaderPublicCount = computed(() => {
    const selected = new Set(selectedReaders.value);
    return readerItems.value
        .filter(reader => selected.has(reader.reader_id))
        .reduce((sum, reader) => sum + Number(reader.public_count || 0), 0);
});
const annotationCount = computed(() => {
    if (scope.value === 'all') return counts.value.all;
    if (scope.value === 'users') return selectedReaderPublicCount.value;
    return counts.value.self;
});
const selectionIncludesPrivate = computed(() => {
    if (scope.value !== 'self') return false;
    const me = (sources.value?.readers || [])
        .find(reader => reader.reader_id === currentUserId.value);
    if (Number(me?.self_private_count || 0) > 0) return true;
    return annotations.value.some(item => (
        item.reader_id === currentUserId.value && Boolean(item.is_private)
    ));
});
const hasSelection = computed(() => (
    annotationCount.value > 0
    || (bottleMode.value !== 'keep' && selectedBottleIds.value.length > 0)
));
const scopeValid = computed(() => scope.value !== 'users' || selectedReaders.value.length > 0);
const canSubmit = computed(() => (
    sourcesLoaded.value
    && mergeEnabled.value
    && hasEpub.value
    && !sourcesLoading.value
    && !submitting.value
    && scopeValid.value
    && hasSelection.value
));
const needsConfirmationMessage = computed(() => {
    const info = needsConfirmation.value;
    if (!info) return '';
    return info.message || t('annotationMerge.needsConfirmMessage', {
        count: info.count,
        threshold: info.threshold,
    });
});

function typeLabel(type) {
    const key = typeKeys[type];
    return key ? t(`annotationMerge.${key}`) : String(type || '');
}

function scopeLabel(value) {
    if (value === 'all') return t('annotationMerge.scopeAll');
    if (value === 'users') return t('annotationMerge.scopeUsers');
    return t('annotationMerge.scopeSelf');
}

function modeLabel(value) {
    return value === 'append' ? t('annotationMerge.modeAppend') : t('annotationMerge.modeOverwrite');
}

function statusLabel(status) {
    const key = `annotationMerge.status.${status}`;
    const translated = t(key);
    return translated === key ? String(status || '') : translated;
}

function statusColor(status) {
    if (status === 'succeeded') return 'success';
    if (status === 'failed') return 'error';
    if (status === 'needs_confirmation') return 'warning';
    if (status === 'running' || status === 'queued') return 'primary';
    return 'secondary';
}

function eventLabel(event) {
    const key = `annotationMerge.events.${event}`;
    const translated = t(key);
    return translated === key ? String(event || '') : translated;
}

function reasonLabel(reason) {
    const key = `annotationMerge.unlocatedReason.${reason}`;
    const translated = t(key);
    return translated === key ? String(reason || '') : translated;
}

function readerLabel(reader) {
    const name = reader.name || reader.username || `#${reader.reader_id}`;
    const isMe = reader.reader_id === currentUserId.value;
    if (isMe) {
        return `${name}（${t('annotationMerge.readerMe')}） · ${t('annotationMerge.readerSelf', {
            public: Number(reader.public_count || 0),
            private: Number(reader.self_private_count || 0),
        })}`;
    }
    return `${name} · ${t('annotationMerge.readerPublic', { count: Number(reader.public_count || 0) })}`;
}

function isRunActive(run) {
    return Boolean(run && (run.status === 'queued' || run.status === 'running'));
}

function runPercent(run) {
    const percent = Number(run?.progress?.percent);
    return Number.isFinite(percent) ? Math.min(100, Math.max(0, percent)) : 0;
}

function progressLabel(run) {
    const stage = run?.progress?.stage || run?.status || '';
    const key = `annotationMerge.stages.${stage}`;
    const translated = t(key);
    const label = translated === key ? stage : translated;
    return t('annotationMerge.progressLabel', { stage: label, percent: runPercent(run) });
}

function runStats(run) {
    const stats = run?.stats || {};
    const keys = ['annotations', 'highlights', 'footnotes', 'unlocated', 'bottles', 'skipped', 'stripped'];
    return keys
        .map(key => ({
            key,
            label: t(`annotationMerge.runStats.${key}`),
            value: Number(stats[key] || 0),
        }))
        .filter(item => item.value > 0);
}

function runReportUnlocated(run) {
    return Array.isArray(run?.report?.unlocated) ? run.report.unlocated : [];
}

function setFeedback(type, message) {
    feedback.value = { type, message };
}

function stopPolling() {
    if (pollTimer) {
        clearInterval(pollTimer);
        pollTimer = null;
    }
}

function resetBottleForm() {
    bottleForm.value = { message: '', nickname: '', address: '' };
    editingBottleId.value = null;
}

function resetState() {
    stopPolling();
    activeTab.value = 'generate';
    sources.value = null;
    runs.value = [];
    runEvents.value = {};
    feedback.value = null;
    needsConfirmation.value = null;
    currentRun.value = null;
    expandedRunId.value = null;
    rollbackTargetId.value = null;
    rollingBackId.value = null;
    cancellingId.value = null;
    scope.value = 'self';
    selectedReaders.value = [];
    mode.value = 'overwrite';
    writeProfiles.value = true;
    bottleMode.value = 'keep';
    selectedBottleIds.value = [];
    bottleSelectionInitialized.value = false;
    resetBottleForm();
}

function close() {
    stopPolling();
    emit('update:modelValue', false);
}

function handleVisible(value) {
    if (!value) close();
}

async function callBackend(url, options = {}) {
    try {
        const response = await backend(url, options);
        return response || { err: 'annotationMerge.empty', msg: t('annotationMerge.requestFailed') };
    } catch (error) {
        return {
            err: 'annotationMerge.network',
            msg: error?.message || t('annotationMerge.requestFailed'),
        };
    }
}

function errorMessage(response) {
    return response?.msg || t('annotationMerge.requestFailed');
}

async function loadSources() {
    if (!bookId.value) return;
    sourcesLoading.value = true;
    const response = await callBackend(`/admin/book/${bookId.value}/annotation-merge/sources`);
    if (response.err === 'ok') {
        sources.value = response;
        const validIds = new Set((response.bottles || []).map(bottle => bottle.id));
        if (!bottleSelectionInitialized.value) {
            selectedBottleIds.value = [...validIds];
            bottleSelectionInitialized.value = true;
        } else {
            selectedBottleIds.value = selectedBottleIds.value.filter(id => validIds.has(id));
        }
        const readerIds = new Set((response.readers || []).map(reader => reader.reader_id));
        selectedReaders.value = selectedReaders.value.filter(id => readerIds.has(id));
    } else {
        setFeedback('error', errorMessage(response));
    }
    sourcesLoading.value = false;
}

async function loadRuns() {
    if (!bookId.value) return;
    runsLoading.value = true;
    const response = await callBackend(`/admin/book/${bookId.value}/annotation-merge/runs`);
    if (response.err === 'ok') {
        runs.value = response.runs || [];
    } else {
        setFeedback('error', errorMessage(response));
    }
    runsLoading.value = false;
}

function updateRunInList(run) {
    if (!run) return;
    const index = runs.value.findIndex(item => item.id === run.id);
    if (index >= 0) {
        const next = [...runs.value];
        next[index] = run;
        runs.value = next;
    } else {
        runs.value = [run, ...runs.value];
    }
}

function handleRunTerminal(run) {
    if (!run) return;
    if (run.status === 'succeeded') {
        setFeedback('success', t('annotationMerge.success', { id: run.output_book_id }));
        loadSources();
    } else if (run.status === 'needs_confirmation') {
        needsConfirmation.value = {
            count: Number(run.report?.unlocatedCount || 0),
            threshold: Number(run.report?.threshold || 0),
            message: run.error_message || '',
        };
        setFeedback('warning', run.error_message || t('annotationMerge.needsConfirmTitle'));
    } else if (run.status === 'failed') {
        setFeedback('error', run.error_message || t('annotationMerge.requestFailed'));
    } else if (run.status === 'cancelled') {
        setFeedback('info', t('annotationMerge.status.cancelled'));
    }
}

async function pollRun(runId) {
    const response = await callBackend(`/admin/annotation-merge/runs/${runId}`);
    if (response.err !== 'ok') {
        stopPolling();
        return;
    }
    const run = response.run;
    currentRun.value = run;
    updateRunInList(run);
    if (!isRunActive(run)) {
        stopPolling();
        handleRunTerminal(run);
    }
}

function startPolling(runId) {
    stopPolling();
    pollTimer = setInterval(() => pollRun(runId), 1500);
}

async function submit(confirmUnlocated = false) {
    if (submitting.value || !bookId.value) return;
    if (!confirmUnlocated && !canSubmit.value) return;
    submitting.value = true;
    needsConfirmation.value = null;
    feedback.value = null;
    const payload = {
        scope: scope.value,
        mode: mode.value,
        writeProfiles: writeProfiles.value,
        readerIds: scope.value === 'users' ? [...selectedReaders.value] : [],
        bottleMode: bottleMode.value,
        bottleIds: bottleMode.value === 'keep' ? [] : [...selectedBottleIds.value],
        confirmUnlocated: Boolean(confirmUnlocated),
    };
    const response = await callBackend(`/admin/book/${bookId.value}/annotation-merge/runs`, {
        method: 'POST',
        body: JSON.stringify(payload),
    });
    submitting.value = false;
    const run = response.run || null;
    if (response.err === 'ok' && run) {
        currentRun.value = run;
        updateRunInList(run);
        if (isRunActive(run)) {
            setFeedback('info', t('annotationMerge.queuedHint'));
            startPolling(run.id);
            loadRuns();
            return;
        }
        handleRunTerminal(run);
        loadRuns();
        emit('created', run);
        return;
    }
    if (response.requiresConfirmation || response.err === 'annotation.merge.unlocated_threshold') {
        const report = response.report || run?.report || {};
        needsConfirmation.value = {
            count: Number(report.unlocatedCount || 0),
            threshold: Number(response.unlocatedThreshold || report.threshold || 0),
            message: response.msg || '',
        };
        if (run) {
            currentRun.value = run;
            updateRunInList(run);
        }
        if (run) loadRuns();
        return;
    }
    if (run) {
        currentRun.value = run;
        updateRunInList(run);
        loadRuns();
    }
    setFeedback('error', errorMessage(response));
}

async function cancelRun(run) {
    if (!run || cancellingId.value) return;
    cancellingId.value = run.id;
    const response = await callBackend(`/admin/annotation-merge/runs/${run.id}/cancel`, {
        method: 'POST',
        body: '{}',
    });
    cancellingId.value = null;
    if (response.err === 'ok' && response.run) {
        updateRunInList(response.run);
        if (currentRun.value?.id === run.id) currentRun.value = response.run;
        setFeedback('info', t('annotationMerge.cancelRequested'));
        if (!isRunActive(response.run)) {
            stopPolling();
            handleRunTerminal(response.run);
        }
    } else {
        setFeedback('error', errorMessage(response));
    }
}

function openRollback(run) {
    rollbackTargetId.value = run.id;
}

async function confirmRollback(run) {
    if (!run || rollingBackId.value) return;
    rollingBackId.value = run.id;
    const response = await callBackend(`/admin/annotation-merge/runs/${run.id}/rollback`, {
        method: 'POST',
        body: '{}',
    });
    rollingBackId.value = null;
    rollbackTargetId.value = null;
    if (response.err === 'ok' && response.run) {
        updateRunInList(response.run);
        if (currentRun.value?.id === run.id) currentRun.value = response.run;
        setFeedback('success', t('annotationMerge.rollbackDone', { id: run.output_book_id }));
        loadRuns();
    } else {
        setFeedback('error', errorMessage(response));
    }
}

async function toggleRunEvents(run) {
    if (expandedRunId.value === run.id) {
        expandedRunId.value = null;
        return;
    }
    expandedRunId.value = run.id;
    if (runEvents.value[run.id]) return;
    const response = await callBackend(`/admin/annotation-merge/runs/${run.id}`);
    if (response.err === 'ok') {
        runEvents.value = {
            ...runEvents.value,
            [run.id]: response.events || [],
        };
        if (response.run) updateRunInList(response.run);
    } else {
        expandedRunId.value = null;
        setFeedback('error', errorMessage(response));
    }
}

function startBottleEdit(bottle) {
    editingBottleId.value = bottle.id;
    bottleForm.value = {
        message: bottle.message || '',
        nickname: bottle.nickname || '',
        address: bottle.address || '',
    };
}

function cancelBottleEdit() {
    resetBottleForm();
}

async function saveBottle() {
    if (!bookId.value || bottleSaving.value) return;
    const message = bottleForm.value.message.trim();
    if (!message) {
        setFeedback('error', t('annotationMerge.bottleRequired'));
        return;
    }
    if (message.length > bottleMaxLength.value) {
        setFeedback('error', t('annotationMerge.bottleTooLong', { count: bottleMaxLength.value }));
        return;
    }
    bottleSaving.value = true;
    const payload = {
        message,
        nickname: bottleForm.value.nickname.trim(),
        address: bottleForm.value.address.trim(),
    };
    const editingId = editingBottleId.value;
    const url = editingId
        ? `/admin/book/${bookId.value}/bottles/${editingId}`
        : `/admin/book/${bookId.value}/bottles`;
    const response = await callBackend(url, {
        method: editingId ? 'PUT' : 'POST',
        body: JSON.stringify(payload),
    });
    bottleSaving.value = false;
    if (response.err === 'ok') {
        resetBottleForm();
        setFeedback('success', t(editingId ? 'annotationMerge.bottleUpdated' : 'annotationMerge.bottleCreated'));
        await loadSources();
    } else {
        setFeedback('error', errorMessage(response));
    }
}

async function removeBottle(bottle) {
    if (!bottle || bottleDeletingId.value) return;
    bottleDeletingId.value = bottle.id;
    const response = await callBackend(`/admin/book/${bookId.value}/bottles/${bottle.id}`, {
        method: 'DELETE',
    });
    bottleDeletingId.value = null;
    if (response.err === 'ok') {
        if (editingBottleId.value === bottle.id) resetBottleForm();
        setFeedback('success', t('annotationMerge.bottleDeleted'));
        await loadSources();
    } else {
        setFeedback('error', errorMessage(response));
    }
}

watch(bottleMode, (value) => {
    if (value !== 'keep' && selectedBottleIds.value.length === 0 && bottles.value.length > 0) {
        selectedBottleIds.value = bottles.value.map(bottle => bottle.id);
    }
});

watch(
    () => [props.modelValue, bookId.value],
    ([visible]) => {
        if (visible && bookId.value) {
            resetState();
            loadSources();
            loadRuns();
        } else if (!visible) {
            stopPolling();
        }
    },
    { immediate: true },
);

onBeforeUnmount(stopPolling);
</script>

<style scoped>
.annotation-merge-card {
    overflow: hidden;
}

.annotation-merge-header {
    padding-bottom: 12px;
}

.annotation-merge-body {
    min-height: 420px;
    max-height: min(72vh, 760px);
}

.annotation-merge-loading {
    display: flex;
    align-items: center;
    gap: 12px;
    min-height: 180px;
    color: rgba(var(--v-theme-on-surface), .7);
}

.annotation-merge-stats {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 10px;
}

.annotation-merge-stat {
    padding: 10px 12px;
    border: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
    border-radius: 12px;
    background: rgba(var(--v-theme-primary), .04);
}

.annotation-merge-stat__label {
    color: rgba(var(--v-theme-on-surface), .65);
    font-size: 12px;
    line-height: 1.4;
}

.annotation-merge-stat__value {
    margin-top: 2px;
    font-size: 22px;
    font-weight: 700;
    line-height: 1.2;
}

.annotation-merge-radio-group {
    flex-wrap: wrap;
    column-gap: 8px;
}

.annotation-merge-switch-row {
    display: flex;
    flex-direction: column;
    gap: 2px;
}

.annotation-merge-preview__list {
    display: grid;
    gap: 8px;
    max-height: 240px;
    overflow-y: auto;
}

.annotation-merge-preview__item {
    padding: 10px 12px;
    border: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
    border-radius: 10px;
}

.annotation-merge-quote {
    color: rgb(var(--v-theme-primary));
}

.annotation-merge-bottle-form {
    background: rgba(var(--v-theme-primary), .025);
}

.annotation-merge-bottle-message {
    overflow-wrap: anywhere;
    white-space: pre-wrap;
}

.annotation-merge-run-list {
    display: grid;
    gap: 4px;
}

.annotation-merge-report summary {
    color: rgb(var(--v-theme-primary));
    font-weight: 500;
}

.annotation-merge-events {
    padding: 10px 12px;
    border-radius: 10px;
    background: rgba(var(--v-theme-on-surface), .04);
}

.annotation-merge-event + .annotation-merge-event {
    margin-top: 4px;
}

@media (max-width: 720px) {
    .annotation-merge-stats {
        grid-template-columns: repeat(2, minmax(0, 1fr));
    }
}

@media (max-width: 440px) {
    .annotation-merge-stats {
        grid-template-columns: 1fr;
    }
}
</style>
