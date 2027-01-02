(function installReaderKeyGuard(global) {
    'use strict';

    var BLOCKING_SELECTOR = [
        'input',
        'textarea',
        'select',
        'button',
        'summary',
        'a[href]',
        '[contenteditable]',
        '[contenteditable="true"]',
        '[contenteditable="plaintext-only"]',
        '[role="textbox"]',
        '[role="searchbox"]',
        '[role="combobox"]',
        '[role="listbox"]',
        '[role="dialog"]',
        '[role="alertdialog"]',
        '[role="button"]',
        '[role="link"]',
        '[role="tab"]',
        '[role="menuitem"]',
        '[role="option"]',
        'dialog',
        '.v-overlay',
        '.v-dialog',
        '.v-bottom-sheet',
        '.v-menu',
        '.v-navigation-drawer',
    ].join(', ');

    function isBlockedTarget(target) {
        if (!target || typeof target.closest !== 'function') return false;
        if (target.isContentEditable) return true;
        return Boolean(target.closest(BLOCKING_SELECTOR));
    }

    function isPagingKey(event) {
        if (!event || event.defaultPrevented) return false;
        var key = event.key;
        if (key === 'ArrowLeft' || key === 'ArrowRight' || key === 'ArrowUp' || key === 'ArrowDown') {
            return true;
        }
        var code = event.keyCode || event.which;
        return code === 37 || code === 38 || code === 39 || code === 40;
    }

    function shouldBlockKeyup(event) {
        if (!isPagingKey(event)) return false;
        // Modified arrow keys belong to the browser, assistive tech or selection,
        // never to page turning.
        if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return true;
        var target = event.target || (global.document && global.document.activeElement);
        return isBlockedTarget(target);
    }

    function install(doc) {
        if (!doc || doc.__talebookReaderKeyGuardInstalled) return;
        doc.__talebookReaderKeyGuardInstalled = true;
        // Registered before Candle Reader mounts, in the bubble phase, so focused
        // controls and dialogs handle the key first; only the reader's own
        // document-level keyup handler is skipped.
        doc.addEventListener('keyup', function (event) {
            if (shouldBlockKeyup(event)) event.stopImmediatePropagation();
        });
    }

    if (global.document) install(global.document);
    global.__talebookReaderKeyGuard = {
        isBlockedTarget: isBlockedTarget,
        isPagingKey: isPagingKey,
        shouldBlockKeyup: shouldBlockKeyup,
        install: install,
    };
})(typeof window !== 'undefined' ? window : globalThis);
