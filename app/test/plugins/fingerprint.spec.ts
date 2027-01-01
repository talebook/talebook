import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import {
    attachFingerprintHeader,
    FINGERPRINT_HEADER,
    fingerprintBindingEnabled,
    getClientFingerprint,
} from '~/utils/fingerprint';

function clearState() {
    document.cookie = 'tb_fp_binding=1; path=/';
    window.localStorage.clear();
}

describe('client fingerprint', () => {
    beforeEach(() => {
        clearState();
    });

    afterEach(() => {
        clearState();
    });

    it('默认关闭时（无 tb_fp_binding 标记）不生成指纹也不附加请求头', () => {
        expect(fingerprintBindingEnabled()).toBe(false);
        expect(getClientFingerprint()).toBe('');
        expect(window.localStorage.getItem('tb_client_fingerprint')).toBeNull();

        const original = { Accept: 'application/json' };
        const result = attachFingerprintHeader(original);
        expect(result).toBe(original);
        expect(new Headers(result).get(FINGERPRINT_HEADER)).toBeNull();
    });

    it('开启后生成稳定指纹并写入 localStorage，刷新后复用', () => {
        document.cookie = 'tb_fp_binding=1; path=/';
        expect(fingerprintBindingEnabled()).toBe(true);

        const first = getClientFingerprint();
        expect(first).toMatch(/^[A-Za-z0-9_-]{16,128}$/);
        expect(window.localStorage.getItem('tb_client_fingerprint')).toBe(first);
        expect(getClientFingerprint()).toBe(first);

        const headers = attachFingerprintHeader({ Accept: 'application/json' });
        expect(headers.get(FINGERPRINT_HEADER)).toBe(first);
        expect(headers.get('Accept')).toBe('application/json');
    });

    it('localStorage 不可用时使用内存回退且保持稳定', () => {
        document.cookie = 'tb_fp_binding=1; path=/';
        const storage = window.localStorage;
        const originalGetItem = storage.getItem.bind(storage);
        const originalSetItem = storage.setItem.bind(storage);
        storage.getItem = () => {
            throw new Error('blocked');
        };
        storage.setItem = () => {
            throw new Error('blocked');
        };
        try {
            const first = getClientFingerprint();
            expect(first).toMatch(/^[A-Za-z0-9_-]{16,128}$/);
            expect(getClientFingerprint()).toBe(first);
        } finally {
            storage.getItem = originalGetItem;
            storage.setItem = originalSetItem;
        }
    });
});
