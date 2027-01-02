import { locale as uiLocale, tr } from './i18n.js';
// Keep indices stable. Lines, history and locked voices refer to these by number.
export const engines = ['edgetts', 'qwen3tts', 'openai', 'doubao', 'doubao3'];
export const modelIndex = (engine) => Math.max(0, engines.indexOf(engine));

export function modelOptions(catalog, labels, selected) {
    return labels.map((label, index) => {
        if (index < 2 || catalog.some((v) => v.engine === engines[index])) return label;
        return index === selected ? label + tr('（未配置）') : null;
    });
}

const presets = [
    ['zh-CN-YunyangNeural', 'Ryan', '男'],
    ['zh-CN-XiaoxiaoNeural', 'Vivian', '女'],
    ['zh-CN-YunjianNeural', 'Dylan', '男'],
];
const chinese = {
    Yunyang: '云扬', Xiaoxiao: '晓晓', Yunjian: '云健', Yunxi: '云希', Yunxia: '云夏', Xiaoyi: '晓伊',
    Xiaobei: '晓北', Xiaoni: '晓妮', HiuGaai: '晓佳', HiuMaan: '晓曼', WanLung: '云龙',
    HsiaoChen: '晓臻', HsiaoYu: '晓雨', YunJhe: '云哲',
};
const accents = {
    'zh-CN': '普通话', 'zh-CN-liaoning': '东北话', 'zh-CN-shaanxi': '陕西话',
    'zh-HK': '粤语（香港）', 'zh-TW': '普通话（台湾）',
};
const languages = new Intl.DisplayNames([uiLocale], { type: 'language' });
const regions = new Intl.DisplayNames([uiLocale], { type: 'region' });

function languageOf(value) {
    const code = String(value || 'zh').trim().replaceAll('_', '-').split('-')[0].toLowerCase();
    if (['中文', '汉语', '國語', '普通话', 'yue', 'cmn', 'und'].includes(code)) return 'zh';
    try {
        return new Intl.Locale(code).language;
    } catch {
        return 'zh';
    }
}

function localeOf(v) {
    return v.locale || v.voice_id.split('-').slice(0, -1).join('-');
}

export function voiceGroup(locale) {
    if (!locale) return '';
    if (accents[locale]) return tr(accents[locale]);
    const region = locale.split('-').find((part) => /^[A-Z]{2}$/.test(part));
    return region ? regions.of(region) : locale;
}

export function voiceTitle(option, model, language = uiLocale) {
    if (!option) return '';
    if (model >= 2) {
        const label = option.label || option[engines[model]];
        return label ? [tr(label), option.gender && tr(option.gender)].filter(Boolean).join(' · ') : '';
    }
    if (model === 1) return option.qwen3tts || option.name;
    const id = option.edgetts;
    if (!id) return option.name;
    const stem = id.split('-').at(-1).replace(/Neural$/, '');
    if (language !== 'zh-CN') return [stem, option.gender && tr(option.gender)].filter(Boolean).join(' · ');
    if (id === 'zh-CN-YunxiaNeural') return '云夏 · 少年男声';
    return [chinese[stem] || stem, option.gender && option.gender + '声'].filter(Boolean).join(' · ');
}

export function bookVoices(catalog, language, saved = []) {
    const code = languageOf(language);
    const edge = catalog.filter((v) => v.engine === 'edgetts' && languageOf(localeOf(v)) === code);
    const items = saved.map((v) => ({ ...v }));
    const byKey = new Map();
    for (const v of items) {
        if (v.edgetts) byKey.set(v.edgetts, v);
        if (v.qwen3tts) byKey.set(v.qwen3tts, v);
    }
    function insert(value) {
        const known = byKey.get(value.edgetts || value.qwen3tts);
        if (known) Object.assign(known, value);
        else items.push(value);
        const item = known || value;
        if (item.edgetts) byKey.set(item.edgetts, item);
        if (item.qwen3tts) byKey.set(item.qwen3tts, item);
    }
    // Preserve the three historical defaults on new Chinese projects, even offline.
    if (!items.length && code === 'zh') {
        for (const [edgetts, qwen3tts, gender] of presets)
            insert({ edgetts, qwen3tts, gender, locale: 'zh-CN' });
    }
    for (const v of edge)
        insert({ edgetts: v.voice_id, locale: localeOf(v), gender: v.gender, sample: v.preview_url });
    if (code === 'zh') {
        for (const [edgetts, , gender] of presets)
            if (!byKey.has(edgetts)) insert({ edgetts, gender, locale: 'zh-CN' });
    }
    for (const v of catalog.filter((v) => v.engine === 'qwen3tts'))
        insert({ qwen3tts: v.voice_id, qwenSample: v.preview_url });
    for (const [, qwen3tts] of presets)
        if (!byKey.has(qwen3tts)) insert({ qwen3tts });
    for (const v of catalog.filter((v) => modelIndex(v.engine) >= 2)) {
        const found = items.find((opt) => opt[v.engine] === v.voice_id);
        const option = { [v.engine]: v.voice_id, label: v.label, gender: v.gender };
        if (found) Object.assign(found, option);
        else items.push(option);
    }
    for (const item of items) {
        if (item.edgetts) item.locale ||= localeOf({ voice_id: item.edgetts });
        item.name = voiceTitle(item, engines.findIndex((engine) => item[engine]), 'zh-CN');
    }
    return { items, code, label: languages.of(code) };
}

export function matchesVoice(option, model, code) {
    if (model >= 2) return !!option[engines[model]];
    return model === 1 ? !!option.qwen3tts : !!option.edgetts && languageOf(option.locale) === code;
}
