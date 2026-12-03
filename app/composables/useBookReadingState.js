import { ref, watch } from 'vue';

export const READING_STATE = { UNREAD: 0, READING: 1, FINISHED: 2 };

const MILLISECONDS_PER_DAY = 24 * 60 * 60 * 1000;

export const calculateReadDays = (readDate, now = Date.now()) => {
  // 详情页显示已过去的整天数。旧记录可能缺日期，客户端时钟也可能早于记录时间。
  const startedAt = Date.parse(readDate || '');
  const currentTime = typeof now === 'number' ? now : Date.parse(now);
  if (!Number.isFinite(startedAt) || !Number.isFinite(currentTime)) {
    return 0;
  }
  return Math.max(0, Math.floor((currentTime - startedAt) / MILLISECONDS_PER_DAY));
};

export const useBookReadingState = ({ bookId, isLogin, backend, now = Date.now }) => {
  const isInShelf = ref(false);
  const readingState = ref(READING_STATE.UNREAD);
  const readDays = ref(0);
  const lastReadTime = ref('');
  let requestId = 0;

  const reset = () => {
    isInShelf.value = false;
    readingState.value = READING_STATE.UNREAD;
    readDays.value = 0;
    lastReadTime.value = '';
  };

  const load = async (targetBookId, targetRequestId) => {
    try {
      const rsp = await backend(`/book/${targetBookId}/readstate`);
      // 快速切换 A → B → A 时书籍 ID 会重复，仍需用请求序号识别旧响应。
      // 退出登录后才返回的响应也不能把旧账号的状态填回页面。
      if (targetRequestId !== requestId || bookId.value !== targetBookId || !isLogin.value) {
        return;
      }
      if (rsp.err === 'ok') {
        isInShelf.value = !!rsp.wants;
        readingState.value = rsp.read_state || READING_STATE.UNREAD;
        lastReadTime.value = rsp.read_date || '';
        readDays.value = readingState.value === READING_STATE.READING
          ? calculateReadDays(lastReadTime.value, now())
          : 0;
      }
    } catch (e) {
      console.error('Failed to load reading state:', e);
    }
  };

  watch([bookId, isLogin], ([targetBookId, loggedIn]) => {
    const targetRequestId = ++requestId;
    // 先清空上一本书的状态，避免新请求完成前显示错误的书架标记和阅读天数。
    reset();
    if (targetBookId && loggedIn) {
      load(targetBookId, targetRequestId);
    }
  }, { immediate: true });

  return {
    isInShelf,
    readingState,
    readDays,
    lastReadTime,
  };
};
