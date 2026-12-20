const audienceLabels = {
  user: '用户接口',
  admin: '管理接口',
};

const wide = window.matchMedia('(min-width: 56rem)');
const viewport = document.createElement('meta');
viewport.name = 'viewport';
viewport.content = 'width=device-width, initial-scale=1';
document.head.append(viewport);

const styles = document.createElement('link');
styles.rel = 'stylesheet';
styles.href = './api-contents.css';
document.head.append(styles);

export function addContents() {
  if (document.querySelector('#api-contents')) return;

  const root = document.querySelector('#swagger-ui');
  const details = document.createElement('details');
  details.id = 'api-contents';
  details.lang = 'zh-CN';
  details.open = wide.matches;
  const title = document.createElement('summary');
  title.id = 'api-contents-title';
  title.textContent = '本页目录';
  const nav = document.createElement('nav');
  nav.setAttribute('aria-labelledby', title.id);
  details.append(title, nav);
  root.before(details);
  document.body.classList.add('api-docs-layout');
  root.setAttribute('role', 'main');
  wide.addEventListener('change', (event) => {
    if (details.contains(document.activeElement) && !event.matches) title.focus();
    details.open = event.matches;
  });

  let headings = [];
  let links = [];
  let currentLink;
  let selection;
  let pendingFrame;
  const markCurrent = () => {
    const selected = selection && Math.abs(window.scrollY - selection.scrollY) < 2
      ? headings.indexOf(selection.heading)
      : -1;
    const atBottom = document.documentElement.scrollHeight - window.scrollY - window.innerHeight < 2;
    const activeLine = atBottom ? window.innerHeight - 16 : 32;
    const visible = headings.findLastIndex((heading) => heading.getBoundingClientRect().top <= activeLine);
    const link = links[selected >= 0 ? selected : Math.max(visible, 0)];
    if (link === currentLink) return;
    currentLink?.removeAttribute('aria-current');
    currentLink = link;
    currentLink?.setAttribute('aria-current', 'location');
  };
  const scheduleCurrent = () => {
    if (pendingFrame) return;
    pendingFrame = requestAnimationFrame(() => {
      pendingFrame = undefined;
      markCurrent();
    });
  };
  const refresh = () => {
    const next = [...root.querySelectorAll('.opblock-tag[data-tag]')];
    if (next.length === headings.length && next.every((heading, index) => heading === headings[index])) return;
    headings = next;
    const groups = new Map();
    links = headings.map((heading) => {
      const [audience, topic] = heading.dataset.tag.split(' - ');
      if (!groups.has(audience)) {
        const label = document.createElement('p');
        label.textContent = audienceLabels[audience];
        groups.set(audience, [label, document.createElement('ul')]);
      }
      const [label, list] = groups.get(audience);
      const [, name] = topic.split(' | ');
      const item = document.createElement('li');
      const link = document.createElement('a');
      link.href = heading.querySelector('a[href]').hash;
      link.textContent = name.replace(/^OPDS /, '');
      link.setAttribute('aria-label', label.textContent + ' · ' + link.textContent);
      link.addEventListener('click', (event) => {
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        heading.querySelector('button[aria-expanded="false"]')?.click();
        if (location.hash !== link.hash) location.hash = link.hash;
        requestAnimationFrame(() => {
          heading.tabIndex = -1;
          heading.focus({ preventScroll: true });
          if (!wide.matches) details.open = false;
          heading.scrollIntoView();
          selection = { heading, scrollY: window.scrollY };
          markCurrent();
        });
      });
      item.append(link);
      list.append(item);
      return link;
    });
    nav.replaceChildren(...[...groups.values()].flat());
    details.hidden = links.length === 0;
    scheduleCurrent();
  };

  details.hidden = true;
  new MutationObserver(refresh).observe(root, { childList: true, subtree: true });
  window.addEventListener('scroll', scheduleCurrent, { passive: true });
  window.addEventListener('resize', scheduleCurrent);
  refresh();
}
