// 客户端指纹：用于 SECURITY_FINGERPRINT_BINDING 开启时的会话绑定。
// 仅当后端下发 tb_fp_binding 标记 cookie（表示指纹绑定开关已开启）时才生成并上报；
// 默认关闭时不会读写 localStorage，也不会附加任何额外请求头（零行为变化）。

const STORAGE_KEY = 'tb_client_fingerprint';
const BINDING_FLAG_COOKIE = 'tb_fp_binding';
export const FINGERPRINT_HEADER = 'X-Talebook-Fingerprint';
const FINGERPRINT_PATTERN = /^[A-Za-z0-9_-]{16,128}$/;
let memoryFingerprint = '';

function readCookie(name) {
  if (typeof document === 'undefined' || !document.cookie) return '';
  const prefix = name + '=';
  for (const part of document.cookie.split(';')) {
    const item = part.trim();
    if (item.startsWith(prefix)) return decodeURIComponent(item.slice(prefix.length));
  }
  return '';
}

function randomFingerprint() {
  if (typeof crypto !== 'undefined' && typeof crypto.getRandomValues === 'function') {
    const bytes = new Uint8Array(18);
    crypto.getRandomValues(bytes);
    return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
  }
  let value = '';
  while (value.length < 32) {
    value += Math.random().toString(36).slice(2);
  }
  return value.slice(0, 32);
}

export function fingerprintBindingEnabled() {
  return readCookie(BINDING_FLAG_COOKIE) === '1';
}

export function getClientFingerprint() {
  if (!fingerprintBindingEnabled()) return '';
  try {
    let value = window.localStorage.getItem(STORAGE_KEY);
    if (!value || !FINGERPRINT_PATTERN.test(value)) {
      value = randomFingerprint();
      window.localStorage.setItem(STORAGE_KEY, value);
    }
    return value;
  } catch (e) {
    // 隐私模式等 localStorage 不可用时，退化为当前页面内存中的稳定指纹。
    if (!memoryFingerprint) memoryFingerprint = randomFingerprint();
    return memoryFingerprint;
  }
}

export function attachFingerprintHeader(headers) {
  const fingerprint = getClientFingerprint();
  if (!fingerprint) return headers;
  const result = headers instanceof Headers ? headers : new Headers(headers || {});
  result.set(FINGERPRINT_HEADER, fingerprint);
  return result;
}
