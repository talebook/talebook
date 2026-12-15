import { locale, tr } from './i18n.js';
import { voiceTags } from './script-row.js';

function label(tag) {
    if (locale === 'zh-CN') return tag.zh;
    if (locale === 'ru-RU') return tag.ru;
    return tag.en.charAt(0).toUpperCase() + tag.en.slice(1);
}

// Use a non-modal popover so returning to the script never shifts the page.
export function showTagPicker({ anchor, rect, engine, current, apply, cancel, literal }) {
    const menu = document.getElementById('voiceTagMenu');
    if (menu.matches(':popover-open')) menu.hidePopover();
    const field = document.createElement('input');
    field.type = 'search';
    field.placeholder = tr('搜索语音标签');
    field.setAttribute('aria-label', field.placeholder);
    const choices = document.createElement('div');
    choices.className = 'tag-choices';
    const note = document.createElement('p');
    note.textContent = engine === 'doubao3' ? tr('当前模型直接使用语音标签。')
        : ['openai', 'doubao'].includes(engine) ? tr('当前模型以提示词表达语气。') : tr('当前模型会跳过语音标签。');
    menu.replaceChildren(field, choices, note);
    function action(text, token) {
        const button = document.createElement('button');
        button.textContent = text;
        button.onclick = () => {
            menu.hidePopover();
            apply(token);
        };
        return button;
    }
    if (current || literal) {
        const extra = current ? action(tr('移除标签'), '') : action(tr('输入普通左括号 ['), '[');
        extra.className = current ? 'tag-remove' : 'tag-literal';
        menu.append(extra);
    }
    function filter() {
        const query = field.value.trim().toLowerCase();
        choices.replaceChildren();
        for (const kind of ['tone', 'sound']) {
            const group = document.createElement('div');
            for (const tag of voiceTags) {
                if (tag.kind !== kind || ![tag.en, tag.zh, tag.ru, ...tag.aliases].some((s) => s.toLowerCase().includes(query))) continue;
                const token = '[' + (locale === 'zh-CN' ? tag.zh : tag.en) + ']';
                const option = action(label(tag), token);
                option.title = token;
                if (current) option.setAttribute('aria-pressed', String(current === tag));
                group.append(option);
            }
            if (!group.childElementCount) continue;
            const heading = document.createElement('h3');
            heading.textContent = kind === 'tone' ? tr('语气与表达') : tr('人声动作');
            choices.append(heading, group);
        }
        if (!choices.childElementCount) choices.textContent = tr('没有匹配的标签');
        choices.scrollTop = 0;
    }
    field.oninput = filter;
    menu.onkeydown = (e) => {
        if (e.isComposing) return;
        const items = [...menu.querySelectorAll('button')];
        const index = items.indexOf(document.activeElement);
        if (e.key === 'Escape') {
            e.preventDefault();
            menu.hidePopover();
            cancel();
        } else if (e.key === 'Enter' && e.target === field) {
            e.preventDefault();
            choices.querySelector('button')?.click();
        } else if (['ArrowUp', 'ArrowDown'].includes(e.key) && items.length) {
            e.preventDefault();
            const controls = [field, ...items];
            controls[(index + 1 + (e.key === 'ArrowDown' ? 1 : -1) + controls.length) % controls.length].focus();
        }
    };
    filter();
    menu.ontoggle = () => anchor.setAttribute('aria-expanded', String(menu.matches(':popover-open')));
    menu.showPopover();
    const left = Math.max(8, Math.min(rect.left, innerWidth - menu.offsetWidth - 8));
    const top = rect.bottom + 6 + menu.offsetHeight <= innerHeight - 8
        ? rect.bottom + 6 : Math.max(8, rect.top - 6 - menu.offsetHeight);
    menu.style.left = left + 'px';
    menu.style.top = top + 'px';
    field.focus({ preventScroll: true });
}
