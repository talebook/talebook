// i18n.config.ts
import enUSMessages from './i18n/locales/en-US.json'
import ruRUMessages from './i18n/locales/ru-RU.json'
import zhCNMessages from './i18n/locales/zh-CN.json'

const zhCNDateTimeFormats = {
  short: {
    year: 'numeric',
    month: 'short',
    day: 'numeric'
  },
  long: {
    year: 'numeric',
    month: 'long',
    day: 'numeric',
    weekday: 'long',
    hour: 'numeric',
    minute: 'numeric'
  }
}

const enUSDateTimeFormats = {
  short: {
    year: 'numeric',
    month: 'short',
    day: 'numeric'
  },
  long: {
    year: 'numeric',
    month: 'long',
    day: 'numeric',
    weekday: 'long',
    hour: 'numeric',
    minute: 'numeric',
    hour12: true
  }
}

const ruRUDateTimeFormats = {
  short: { year: 'numeric', month: 'short', day: 'numeric' },
  long: {
    year: 'numeric', month: 'long', day: 'numeric', weekday: 'long',
    hour: 'numeric', minute: 'numeric', hour12: false
  }
}

const zhCNNumberFormats = {
  currency: {
    style: 'currency',
    currency: 'CNY'
  }
}

const enUSNumberFormats = {
  currency: {
    style: 'currency',
    currency: 'USD'
  }
}

export default defineI18nConfig(() => ({
  legacy: false,
  locale: 'zh-CN',
  // Use the same Chinese catalog for missing locale keys in SSR and on the client.
  fallbackLocale: {
    zh: ['zh-CN'],
    default: ['zh-CN']
  },
  messages: {
    zh: zhCNMessages,
    'zh-CN': zhCNMessages,
    'en-US': enUSMessages,
    'ru-RU': ruRUMessages
  },
  
  // 日期时间格式化
  datetimeFormats: {
    zh: zhCNDateTimeFormats,
    'zh-CN': zhCNDateTimeFormats,
    'en-US': enUSDateTimeFormats,
    'ru-RU': ruRUDateTimeFormats,
  },
  
  // 数字格式化
  numberFormats: {
    zh: zhCNNumberFormats,
    'zh-CN': zhCNNumberFormats,
    'en-US': enUSNumberFormats,
    'ru-RU': { currency: { style: 'currency', currency: 'RUB' } }
  }
}))
