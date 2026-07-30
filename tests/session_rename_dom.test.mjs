import assert from 'node:assert/strict';
import test from 'node:test';

class FakeClassList {
  constructor() { this.values = new Set(); }
  add(...names) { names.forEach(name => this.values.add(name)); }
  remove(...names) { names.forEach(name => this.values.delete(name)); }
  contains(name) { return this.values.has(name); }
}

class FakeElement {
  constructor(tagName) {
    this.tagName = tagName.toUpperCase();
    this.children = [];
    this.attributes = new Map();
    this.classList = new FakeClassList();
    this.listeners = new Map();
    this.isConnected = true;
    this.disabled = false;
    this.value = '';
    this._text = '';
  }

  set className(value) {
    this.classList = new FakeClassList();
    value.split(/\s+/).filter(Boolean).forEach(name => this.classList.add(name));
  }

  get className() { return [...this.classList.values].join(' '); }
  set textContent(value) {
    this.children.forEach(child => { child.isConnected = false; });
    this.children = [];
    this._text = String(value);
  }
  get textContent() {
    return this.children.length
      ? this.children.map(child => child.textContent).join('')
      : this._text;
  }

  append(...children) {
    this._text = '';
    children.forEach(child => {
      child.parentElement = this;
      child.isConnected = true;
      this.children.push(child);
    });
  }

  appendChild(child) { this.append(child); return child; }
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  getAttribute(name) { return this.attributes.get(name) ?? null; }
  removeAttribute(name) { this.attributes.delete(name); }
  addEventListener(type, listener) {
    const listeners = this.listeners.get(type) || [];
    listeners.push(listener);
    this.listeners.set(type, listeners);
  }
  async emit(type, overrides = {}) {
    const event = {
      key: '',
      preventDefault() {},
      stopPropagation() {},
      ...overrides,
    };
    const results = (this.listeners.get(type) || []).map(listener => listener(event));
    await Promise.all(results);
  }
  focus() { document.activeElement = this; this.focusCount = (this.focusCount || 0) + 1; }
  select() { this.selected = true; }
}

globalThis.document = {
  activeElement: null,
  createElement: tagName => new FakeElement(tagName),
};
globalThis.requestAnimationFrame = callback => { callback(); return 1; };

const { openSessionRenameEditor } = await import('../static/js/sessionRename.js');

function makeFixture(title = 'Eski sohbet') {
  const host = new FakeElement('span');
  const trigger = new FakeElement('button');
  host.textContent = title;
  return { host, trigger };
}

test('editor has one accessible flow, initial focus, and Escape cancellation', async () => {
  const { host, trigger } = makeFixture();
  let saveCalls = 0;
  const editor = openSessionRenameEditor({
    host,
    currentTitle: 'Eski sohbet',
    trigger,
    onSave: async () => { saveCalls += 1; },
  });

  assert.equal(editor.form.getAttribute('aria-label'), 'Sohbeti yeniden adlandır');
  assert.equal(editor.input.getAttribute('aria-label'), 'Sohbeti yeniden adlandır');
  assert.equal(editor.input.value, 'Eski sohbet');
  assert.equal(document.activeElement, editor.input);

  const repeated = openSessionRenameEditor({
    host,
    currentTitle: 'Eski sohbet',
    trigger,
    onSave: async () => { saveCalls += 1; },
  });
  assert.equal(repeated, editor);
  assert.equal(host.children.length, 1);

  await editor.input.emit('keydown', { key: 'Escape', preventDefault() {} });
  assert.equal(saveCalls, 0);
  assert.equal(host.textContent, 'Eski sohbet');
  assert.equal(document.activeElement, trigger);
});

test('whitespace is rejected and a valid submit saves exactly once', async () => {
  const { host, trigger } = makeFixture();
  const saved = [];
  let finishCount = 0;
  const editor = openSessionRenameEditor({
    host,
    currentTitle: 'Eski sohbet',
    trigger,
    onSave: async title => { saved.push(title); },
    onFinish: () => { finishCount += 1; },
  });

  editor.input.value = '   ';
  await editor.form.emit('submit');
  assert.equal(saved.length, 0);
  assert.equal(editor.input.getAttribute('aria-invalid'), 'true');
  assert.equal(editor.form.textContent.includes('Sohbet adı boş bırakılamaz.'), true);

  editor.input.value = 'Yeni sohbet';
  await editor.input.emit('keydown', { key: 'Enter', preventDefault() {} });
  await editor.form.emit('submit');
  assert.deepEqual(saved, ['Yeni sohbet']);
  assert.equal(finishCount, 1);
  assert.equal(host.textContent, 'Yeni sohbet');
  assert.equal(document.activeElement, trigger);
});

test('Cancel avoids save and backend failures stay sanitized and usable', async () => {
  const first = makeFixture();
  let saveCalls = 0;
  const cancelled = openSessionRenameEditor({
    ...first,
    currentTitle: 'Eski sohbet',
    onSave: async () => { saveCalls += 1; },
  });
  const cancelButton = cancelled.form.children[2].children[1];
  await cancelButton.emit('click');
  assert.equal(saveCalls, 0);
  assert.equal(first.host.textContent, 'Eski sohbet');

  const second = makeFixture();
  const failed = openSessionRenameEditor({
    ...second,
    currentTitle: 'Eski sohbet',
    onSave: async () => { throw new Error('credential=/private/detail'); },
  });
  failed.input.value = 'Yeni sohbet';
  await failed.form.emit('submit');
  assert.equal(failed.form.textContent.includes('Sohbet yeniden adlandırılamadı. Tekrar dene.'), true);
  assert.equal(failed.form.textContent.includes('credential'), false);
  assert.equal(failed.input.disabled, false);
  assert.equal(document.activeElement, failed.input);
  failed.cancel();
});
