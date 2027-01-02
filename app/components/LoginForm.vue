<template>
    <div class="login-form">
        <v-card
            v-if="show_login"
            class="elevation-12"
        >
            <v-toolbar
                dark
                color="primary"
            >
                <v-toolbar-title>{{ t('common.welcome') }}</v-toolbar-title>
                <v-spacer />
                <v-btn
                    v-if="allowRegister"
                    rounded
                    color="success"
                    variant="elevated"
                    to="/signup"
                    :class="['text-white', showCloseButton ? 'mr-2' : 'mr-4']"
                >
                    {{ t('auth.signUp') }}
                </v-btn>
                <v-btn
                    v-if="showCloseButton"
                    icon="mdi-close"
                    variant="text"
                    :aria-label="t('common.close')"
                    data-testid="login-prompt-close"
                    @click="emit('cancel')"
                />
            </v-toolbar>
            <v-card-text>
                <v-form @submit.prevent="onLoginClick">
                    <v-text-field
                        v-model="username"
                        prepend-icon="mdi-account"
                        :label="t('auth.username')"
                        type="text"
                        autocomplete="username"
                        :autofocus="autofocus"
                    />
                    <v-text-field
                        id="password"
                        v-model="password"
                        prepend-icon="mdi-lock"
                        :label="t('auth.password')"
                        type="password"
                        autocomplete="current-password"
                    />
                    <p class="text-right">
                        <a
                            class="press-content"
                            href="javascript:void(0)"
                            @click="show_login = !show_login"
                        > {{ t('auth.forgotPassword') }} </a>
                    </p>
                    <div align="center">
                        <v-btn
                            type="submit"
                            large
                            rounded
                            color="primary"
                            :loading="loading"
                        >
                            {{ t('auth.signIn') }}
                        </v-btn>
                    </div>
                </v-form>
            </v-card-text>

            <v-card-text v-if="socials && socials.length > 0">
                <v-divider />
                <div align="center">
                    <br>
                    <small>{{ t('auth.socialLogin') }}</small>
                    <br>
                    <template
                        v-for="s in socials"
                        :key="s.text"
                    >
                        <v-btn
                            small
                            outlined
                            :href="socialLoginUrl(s.value)"
                            class="ma-1"
                        >
                            {{ s.text }}
                        </v-btn>
                    </template>
                </div>
            </v-card-text>
            <v-alert
                v-if="alert.msg"
                :type="alert.type"
                class="ma-2"
            >
                {{ alert.msg }}
            </v-alert>
        </v-card>

        <v-card
            v-else
            class="elevation-12"
        >
            <v-toolbar
                dark
                color="error"
            >
                <v-toolbar-title>{{ t('auth.resetPassword') }}</v-toolbar-title>
                <v-btn
                    v-if="showCloseButton"
                    icon="mdi-close"
                    variant="text"
                    :aria-label="t('common.close')"
                    @click="emit('cancel')"
                />
            </v-toolbar>
            <v-card-text>
                <v-form @submit.prevent="onResetClick">
                    <v-text-field
                        v-model="username"
                        prepend-icon="mdi-account"
                        :label="t('auth.username')"
                        type="text"
                    />
                    <v-text-field
                        v-model="email"
                        prepend-icon="mdi-email"
                        :label="t('auth.email')"
                        type="text"
                        autocomplete="old-email"
                    />
                    <div
                        align="center"
                        class="mt-4"
                    >
                        <v-btn
                            rounded
                            color=""
                            class="mr-5"
                            @click="show_login = !show_login"
                        >
                            {{ t('common.back') }}
                        </v-btn>
                        <v-btn
                            rounded
                            dark
                            color="error"
                            type="submit"
                            :loading="loading"
                        >
                            {{ t('auth.resetPassword') }}
                        </v-btn>
                    </div>
                </v-form>
            </v-card-text>
            <v-alert
                v-if="alert.msg"
                :type="alert.type"
                class="ma-2"
            >
                {{ alert.msg }}
            </v-alert>
        </v-card>

        <!-- 验证码弹窗 -->
        <v-dialog
            v-model="showCaptchaDialog"
            max-width="500"
            persistent
        >
            <v-card>
                <v-toolbar
                    dark
                    color="primary"
                >
                    <v-toolbar-title>{{ t('captcha.title') }}</v-toolbar-title>
                </v-toolbar>
                <v-card-text>
                    <CaptchaWidget
                        ref="captchaRef"
                        :scene="captchaScene"
                        @verify="onCaptchaVerify"
                        @error="onCaptchaError"
                    />
                </v-card-text>
                <v-card-actions>
                    <v-spacer />
                    <v-btn
                        color="secondary"
                        @click="closeCaptchaDialog"
                    >
                        {{ t('common.cancel') }}
                    </v-btn>
                </v-card-actions>
            </v-card>
        </v-dialog>
    </div>
</template>

<script setup>
import { appendCaptchaData } from '~/utils/captcha';
import { getClientFingerprint } from '@/utils/fingerprint';
import { withBasePath } from '@/utils/base-path';
import { ref, computed, onMounted } from 'vue';
import { useMainStore } from '@/stores/main';
import { useI18n } from 'vue-i18n';
import CaptchaWidget from '~/components/CaptchaWidget.vue';

const props = defineProps({
    returnTo: { type: String, default: '' },
    autofocus: { type: Boolean, default: false },
    showCloseButton: { type: Boolean, default: false },
    hint: { type: String, default: '' },
});
const emit = defineEmits(['success', 'cancel']);

const store = useMainStore();
const { t } = useI18n();
const { $backend } = useNuxtApp();

const username = ref('');
const password = ref('');
const email = ref('');
const show_login = ref(true);
const loading = ref(false);
const alert = ref({
    type: 'error',
    msg: '',
});

// 人机验证相关
const captchaRef = ref(null);
const captchaEnabled = ref(false);
const captchaScenes = ref({
    register: false,
    login: false,
    welcome: false,
    reset: false
});
const captchaVerified = ref(false);
const captchaData = ref(null);
const showCaptchaDialog = ref(false);
const captchaScene = ref('login'); // 当前验证码场景

onMounted(() => {
    checkCaptchaEnabled();
});

// 检查是否启用了验证码
const checkCaptchaEnabled = async () => {
    try {
        const rsp = await $backend('/captcha/config');
        captchaEnabled.value = rsp.config && rsp.config.enabled;
        if (rsp.config && rsp.config.scenes) {
            captchaScenes.value = rsp.config.scenes;
        }
    } catch (e) {
        captchaEnabled.value = false;
    }
};

// 点击登录按钮
const onLoginClick = () => {
    if (!username.value || !password.value) {
        alert.value.type = 'error';
        alert.value.msg = t('errors.networkError');
        return;
    }

    if (captchaEnabled.value && captchaScenes.value.login) {
        // 显示验证码弹窗
        captchaScene.value = 'login';
        captchaVerified.value = false;
        captchaData.value = null;
        showCaptchaDialog.value = true;
    } else {
        // 直接登录
        do_login();
    }
};

// 关闭验证码弹窗
const closeCaptchaDialog = () => {
    showCaptchaDialog.value = false;
    // 取消时不重置验证码，避免不必要的刷新
};

// 验证码验证成功回调
const onCaptchaVerify = (data) => {
    captchaData.value = data;
    captchaVerified.value = true;
    showCaptchaDialog.value = false;
    // 根据场景执行相应操作
    if (captchaScene.value === 'login') {
        do_login();
    } else if (captchaScene.value === 'reset') {
        do_reset();
    }
};

// 验证码错误回调
const onCaptchaError = (msg) => {
    captchaVerified.value = false;
    // 错误信息已经在 CaptchaWidget 内部显示，这里只更新外部状态
    alert.value.type = 'error';
    alert.value.msg = msg;
};

const socials = computed(() => store.sys.socials || []);
const allowRegister = computed(() => store.sys.allow ? store.sys.allow.register : false);

const socialLoginUrl = (provider) => {
    const url = withBasePath('/auth/login/' + provider);
    const doneParams = new URLSearchParams();
    if (props.returnTo) doneParams.set('redirect', props.returnTo);
    // 顶层跳转无法携带自定义请求头，指纹绑定开启时通过短期 cookie 传给 /api/done/ 回调，
    // 不把指纹拼进 URL（避免进入浏览器历史、Referer 与访问日志）。
    const fingerprint = typeof window === 'undefined' ? '' : getClientFingerprint();
    if (fingerprint && typeof document !== 'undefined') {
        document.cookie = 'tb_fp_social=' + encodeURIComponent(fingerprint) + '; path=/; max-age=600; SameSite=Lax';
    }
    const query = doneParams.toString();
    if (!query) return url;

    // Finalize the Talebook session before returning to the source page.
    const callback = withBasePath('/api/done/') + '?' + query;
    return url + '?' + new URLSearchParams({ next: callback });
};

const do_login = async () => {
    loading.value = true;
    alert.value.msg = '';

    var data = new URLSearchParams();
    data.append('username', username.value);
    data.append('password', password.value);

    // 添加验证码参数
    if (captchaEnabled.value && captchaData.value) {
        appendCaptchaData(data, captchaData.value);
    }
    
    try {
        const rsp = await $backend('/user/sign_in', {
            method: 'POST',
            body: data,
        });
        
        if (rsp.err != 'ok') {
            alert.value.type = 'error';
            alert.value.msg = rsp.msg;
            // 如果是验证码错误，在验证码组件内显示错误
            if (captchaEnabled.value && captchaRef.value && rsp.err === 'captcha.invalid') {
                captchaRef.value.showError(rsp.msg);
                captchaVerified.value = false;
                captchaData.value = null;
            } else if (captchaEnabled.value && captchaRef.value) {
                // 其他错误（如密码错误）只重置验证码
                captchaRef.value.reset();
                captchaVerified.value = false;
                captchaData.value = null;
            }
        } else {
            // Refresh user info
            const info = await $backend('/user/info');
            store.login(info);
            emit('success', info);
        }
    } catch (e) {
        alert.value.type = 'error';
        alert.value.msg = t('errors.networkError');
    } finally {
        loading.value = false;
    }
};

// 点击重置密码按钮
const onResetClick = () => {
    if (!username.value || !email.value) {
        alert.value.type = 'error';
        alert.value.msg = t('errors.networkError');
        return;
    }

    if (captchaEnabled.value && captchaScenes.value.reset) {
        // 显示验证码弹窗
        captchaScene.value = 'reset';
        captchaVerified.value = false;
        captchaData.value = null;
        showCaptchaDialog.value = true;
    } else {
        // 直接重置
        do_reset();
    }
};

const do_reset = async () => {
    loading.value = true;
    alert.value.msg = '';
    
    var data = new URLSearchParams();
    data.append('username', username.value);
    data.append('email', email.value);

    // 添加验证码参数
    if (captchaEnabled.value && captchaData.value) {
        appendCaptchaData(data, captchaData.value);
    }
    
    try {
        const rsp = await $backend('/user/reset', {
            method: 'POST',
            body: data,
        });
        
        if (rsp.err == 'ok') {
            alert.value.type = 'success';
            alert.value.msg = t('auth.resetSuccess');
        } else {
            alert.value.type = 'error';
            alert.value.msg = rsp.msg;
            // 如果是验证码错误，在验证码组件内显示错误
            if (captchaEnabled.value && captchaRef.value && rsp.err === 'captcha.invalid') {
                captchaRef.value.showError(rsp.msg);
                captchaVerified.value = false;
                captchaData.value = null;
            } else if (captchaEnabled.value && captchaRef.value) {
                // 其他错误（如用户不存在）只重置验证码
                captchaRef.value.reset();
                captchaVerified.value = false;
                captchaData.value = null;
            }
        }
    } catch (e) {
        alert.value.type = 'error';
        alert.value.msg = t('errors.networkError');
    } finally {
        loading.value = false;
    }
};
</script>

<style scoped>
.login-form {
    width: 100%;
}
</style>
