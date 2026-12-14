// The whole chapter is one editing host. Convert browser ranges to plain text
// positions; the speaker, pause handles and controls are not part of the text.
export function readSelection(root) {
    const selection = root.ownerDocument.getSelection();
    if (!selection?.rangeCount || !root.children.length) return null;
    const range = selection.getRangeAt(0);
    if (!root.contains(range.startContainer) || !root.contains(range.endContainer)) return null;
    function point(node, offset, end) {
        if (node === root) {
            const index = Math.max(0, Math.min(root.children.length - 1, offset - Number(end)));
            const text = root.children[index].querySelector('.line-copy');
            return { index, offset: end || offset === root.children.length ? text.textContent.length : 0 };
        }
        const row = (node.parentElement && node.nodeType === 3 ? node.parentElement : node).closest('.line');
        if (!row) return null;
        const index = Number(row.dataset.index);
        const text = row.querySelector('.line-copy');
        if (!text.contains(node)) {
            const position = root.ownerDocument.createRange();
            position.selectNodeContents(text);
            return { index, offset: position.comparePoint(node, offset) < 0 ? 0 : text.textContent.length };
        }
        const prefix = root.ownerDocument.createRange();
        prefix.selectNodeContents(text);
        prefix.setEnd(node, offset);
        return { index, offset: prefix.toString().length };
    }
    const start = point(range.startContainer, range.startOffset, false);
    const end = range.collapsed ? start : point(range.endContainer, range.endOffset, true);
    return start && end ? { start, end, backward: !range.collapsed &&
        selection.anchorNode === range.endContainer && selection.anchorOffset === range.endOffset } : null;
}

export function restoreSelection(root, { start, end = start, backward = false }) {
    const doc = root.ownerDocument;
    function at({ index, offset }) {
        const text = root.children[index].querySelector('.line-copy');
        const nodes = doc.createTreeWalker(text, NodeFilter.SHOW_TEXT);
        while (nodes.nextNode()) {
            if (offset <= nodes.currentNode.length) {
                // A speech cue is a single atomic control; never restore a caret inside its button.
                const tag = nodes.currentNode.parentElement.closest('.voice-tag');
                if (tag) return [text, Array.prototype.indexOf.call(text.childNodes, tag) + Number(offset > 0)];
                return [nodes.currentNode, offset];
            }
            offset -= nodes.currentNode.length;
        }
        return [text, text.childNodes.length];
    }
    root.focus({ preventScroll: true });
    const a = at(start), b = at(end);
    doc.getSelection().setBaseAndExtent(...(backward ? b : a), ...(backward ? a : b));
}

export function selectedText(lines, { start, end }) {
    return lines.slice(start.index, end.index + 1).map((line, i, rows) =>
        line.text.slice(i ? 0 : start.offset, i === rows.length - 1 ? end.offset : undefined)
    ).join('\n');
}
