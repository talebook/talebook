// Stable IDs are stored in the editor profile. Only shipped artwork can be selected.
export const collections = [
    ['city', '现代都市', [
        '小学生', '双辫女孩', '眼镜少年', '短发少女', '运动员',
        '大学生', '青年警探', '女记者', '商务男士', '女教师',
        '医生', '护士', '司机', '母亲', '工人',
        '邻家阿姨', '大叔', '奶奶', '老学者', '园艺师',
        '歌手', '画家', '律师', '经理', '女科学家',
    ]],
    ['historical', '古风仙侠', [
        '书生', '女侠', '小和尚', '小丫头', '皇子',
        '公主', '皇帝', '皇后', '丞相', '侍女',
        '道士', '仙子', '仙尊', '将军', '女将军',
        '商人', '掌柜', '老夫人', '老僧', '郎中',
        '游侠', '蒙面女子', '乐师', '仙君', '魔女',
    ]],
    ['fantasy', '西方奇幻', [
        '吟游诗人', '红发勇者', '老巫师', '女骑士', '矮人王',
        '精灵领主', '精灵公主', '炼金师', '小精灵', '女法师',
        '兽人祭司', '龙族少女', '狼族少年', '狐灵', '地精商人',
        '老女巫', '圣骑士', '治疗师', '王子', '女王',
        '弓箭手', '游侠', '海盗船长', '学徒', '猫头鹰馆长',
    ]],
    ['mystery', '悬疑科幻', [
        '黑衣学生', '男同学', '班长', '调查员', '女侦探',
        '神秘老人', '幽灵老妇', '班主任', '灵媒', '人偶',
        '黑客', '工程师', '教授', '实验员', '门卫',
        '宇航员', '飞行员', '指挥官', '改造人', '仿生人',
        '机器人', '蒙面特工', '侦探', '白发幽灵', '黑猫',
    ]],
].map(([key, title, names]) => ({
    key, title,
    entries: names.map((name, i) => ({
        id: key + '-' + i, name, sheet: key, x: i % 5, y: Math.floor(i / 5),
    })),
}));

const portraits = new Map(collections.flatMap((group) => group.entries.map((entry) => [entry.id, entry])));
export function paintPortrait(element, id) {
    const portrait = portraits.get(id);
    if (!portrait) return;
    element.textContent = '';
    element.classList.add('illustrated');
    element.style.backgroundImage = 'url("./portraits/' + portrait.sheet + '.webp")';
    element.style.backgroundPosition = portrait.x * 25 + '% ' + portrait.y * 25 + '%';
}
