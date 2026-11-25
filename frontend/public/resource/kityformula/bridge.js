(function () {
  'use strict';

  const parentOrigin = new URL(document.URL).origin;
  let editor;
  let initialSource = '';
  let initialEditorSource = '';
  let initialRequest;

  function reply(type, value) {
    window.parent.postMessage({type, value}, parentOrigin);
  }

  function getSource() {
    // The plugin's get.source command expects an active editing cursor.
    const tree = editor.requestService('syntax.get.objtree');
    return String(editor.requestService('parser.latex.serialization', tree.parsedTree) || '').trim();
  }

  function applyInitialSource() {
    if (!editor || typeof initialRequest !== 'string') return;
    initialSource = initialRequest;
    try {
      editor.execCommand('render', initialSource || '\\placeholder');
      initialEditorSource = getSource();
      reply('kityformula:ready', initialEditorSource);
    } catch {
      reply(initialSource ? 'kityformula:unsupported' : 'kityformula:error');
    }
  }

  window.addEventListener('message', function (event) {
    if (event.source !== window.parent || event.origin !== parentOrigin) return;
    const message = event.data;
    if (message?.type === 'kityformula:init' && typeof message.value === 'string') {
      initialRequest = message.value;
      applyInitialSource();
    } else if (message?.type === 'kityformula:read' && editor) {
      try {
        const current = getSource();
        reply('kityformula:source', current === initialEditorSource ? initialSource : current);
      } catch {
        reply('kityformula:error');
      }
    }
  });

  document.addEventListener('DOMContentLoaded', function () {
    const container = document.getElementById('kf-editor-container');
    try {
      const factory = kf.EditorFactory.create(container, {render: {fontsize: 40}, resource: {path: 'resource/'}});
      factory.ready(function () {
        editor = this;
        const input = container.querySelector('.kf-editor-input-box');
        input.setAttribute('aria-label', '公式输入');
        editor.requestService('ui.toolbar.enable');
        container.addEventListener('pointerdown', function () {
          if (document.activeElement !== input) editor.execCommand('focus');
        }, true);
        applyInitialSource();
      });
    } catch (error) {
      console.warn('KityFormula 初始化失败', error);
      reply('kityformula:error');
    }
  });
})();
