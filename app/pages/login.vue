<template>
    <div class="login-container">
        <v-row
            justify="center"
            class="mt-8"
        >
            <v-col
                cols="12"
                sm="8"
                md="4"
            >
                <LoginForm
                    :return-to="postLoginPath"
                    @success="onLoginSuccess"
                />
            </v-col>
        </v-row>
    </div>
</template>

<script setup>
import { computed, onMounted } from 'vue';
import { useMainStore } from '@/stores/main';
import { loginReturnPath } from '@/utils/login-redirect';
import { useI18n } from 'vue-i18n';
import LoginForm from '~/components/LoginForm.vue';

const route = useRoute();
const store = useMainStore();
const { t } = useI18n();
const { $backend } = useNuxtApp();

const postLoginPath = computed(() => loginReturnPath(route.query.redirect ?? route.query.next, route.hash));

// 控制是否显示导航栏（可作为开关使用）
const showNavbar = true; // 后期可通过配置或环境变量控制
store.setNavbar(showNavbar);

// 独立登录页仍可直接访问：已登录时直接回到目标页面。
onMounted(async () => {
    try {
        const rsp = await $backend('/user/info');
        store.login(rsp);
        if (rsp.user && rsp.user.is_login) {
            onLoginSuccess();
        }
    } catch (e) {
        // ignore error
    }
});

const onLoginSuccess = () => {
    store.setNavbar(true);
    // The target can also be a reader page served directly by the backend.
    window.location.replace(postLoginPath.value);
};

useHead(() => ({
    title: t('auth.signIn')
}));
</script>

<style scoped>
.login-container {
    min-height: calc(100vh - 120px);
}
</style>
