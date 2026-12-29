import { describe, expect, it } from 'vitest';
import { mount } from '@vue/test-utils';
import ReaderChapterContent from '@/components/ReaderChapterContent.vue';

const payload = '<img src=x onerror="alert(1)"><script>alert(2)</script> & "quoted" \'single\'';

describe('ReaderChapterContent.vue', () => {
    it('renders TXT title and content as escaped plain text', () => {
        const content = `第一行 ${payload}\n\n第二行 <b>不是标签</b>`;
        const title = `<b>${payload}</b>`;
        const wrapper = mount(ReaderChapterContent, {
            props: { title, content },
        });

        expect(wrapper.classes()).toContain('novel-content');
        expect(wrapper.get('h3').text()).toBe(title);
        expect(wrapper.get('.novel-text').element.textContent).toBe(content);
        expect(wrapper.findAll('img')).toHaveLength(0);
        expect(wrapper.findAll('script')).toHaveLength(0);
        expect(wrapper.findAll('b')).toHaveLength(0);
        expect(wrapper.html()).not.toContain('<img');
        expect(wrapper.html()).not.toContain('<script');
    });

    it('renders online chapter lines as separate escaped paragraphs', () => {
        const content = `${payload}\n第二段 <em>强调</em>\n`;
        const wrapper = mount(ReaderChapterContent, {
            props: { title: payload, content, paragraphs: true },
        });

        const paragraphs = wrapper.findAll('p');
        expect(paragraphs).toHaveLength(3);
        expect(paragraphs.map((paragraph) => paragraph.text())).toEqual([
            payload,
            '第二段 <em>强调</em>',
            '',
        ]);
        expect(wrapper.get('h3').text()).toBe(payload);
        expect(wrapper.findAll('img')).toHaveLength(0);
        expect(wrapper.findAll('script')).toHaveLength(0);
        expect(wrapper.findAll('em')).toHaveLength(0);
    });
});
