// 统一复制到剪贴板：安全上下文用 Clipboard API，否则用 execCommand 兜底。
// navigator.clipboard 只在 https / localhost 可用，http 内网部署需要退回到临时节点选中复制。
export function copyText(text) {
  if (!text) return Promise.resolve(false);
  const canUseClipboard = typeof navigator !== 'undefined'
    && navigator.clipboard
    && typeof window !== 'undefined'
    && window.isSecureContext;
  if (canUseClipboard) {
    return navigator.clipboard.writeText(text)
      .then(() => true)
      .catch(() => legacyCopy(text));
  }
  return Promise.resolve(legacyCopy(text));
}

function legacyCopy(text) {
  if (typeof document === 'undefined' || !document.body) return false;
  const holder = document.createElement('span');
  holder.textContent = text;
  holder.style.position = 'fixed';
  holder.style.top = '0';
  holder.style.left = '-9999px';
  holder.style.whiteSpace = 'pre';
  document.body.appendChild(holder);

  const range = document.createRange();
  range.selectNodeContents(holder);
  const selection = typeof window !== 'undefined' ? window.getSelection() : null;
  const saved = [];
  if (selection) {
    for (let i = 0; i < selection.rangeCount; i += 1) saved.push(selection.getRangeAt(i));
    selection.removeAllRanges();
    selection.addRange(range);
  }

  let ok = false;
  try {
    ok = document.execCommand('copy');
  } catch (e) {
    ok = false;
  }

  if (selection) {
    selection.removeAllRanges();
    saved.forEach((savedRange) => selection.addRange(savedRange));
  }
  if (holder.parentNode) holder.parentNode.removeChild(holder);
  return ok;
}
