let activeEditor = null;
let editorSequence = 0;

function restoreFocus(targetOrResolver) {
  const schedule = typeof requestAnimationFrame === 'function'
    ? requestAnimationFrame
    : (callback) => setTimeout(callback, 0);
  schedule(() => {
    const target = typeof targetOrResolver === 'function'
      ? targetOrResolver()
      : targetOrResolver;
    if (!target || typeof target.focus !== 'function') return;
    if (target.isConnected !== false) target.focus();
  });
}

export function openSessionRenameEditor({
  host,
  currentTitle,
  trigger,
  onSave,
  onFinish,
  resolveFocusTarget,
}) {
  if (!host || typeof onSave !== 'function') return null;

  if (activeEditor) {
    if (activeEditor.host === host) {
      activeEditor.input.focus();
      activeEditor.input.select();
      return activeEditor;
    }
    activeEditor.cancel(false);
  }

  const originalText = host.textContent;
  const editorId = `session-rename-${++editorSequence}`;
  const form = document.createElement('form');
  const label = document.createElement('label');
  const input = document.createElement('input');
  const actions = document.createElement('span');
  const saveButton = document.createElement('button');
  const cancelButton = document.createElement('button');
  const status = document.createElement('span');

  form.className = 'session-rename-editor';
  form.setAttribute('aria-label', 'Sohbeti yeniden adlandır');
  form.noValidate = true;

  label.className = 'session-rename-label';
  label.htmlFor = editorId;
  label.textContent = 'Sohbet adı';

  input.id = editorId;
  input.type = 'text';
  input.className = 'session-rename-input';
  input.value = currentTitle || '';
  input.setAttribute('aria-label', 'Sohbeti yeniden adlandır');
  input.setAttribute('aria-describedby', `${editorId}-status`);

  actions.className = 'session-rename-actions';
  saveButton.type = 'submit';
  saveButton.className = 'session-rename-save';
  saveButton.textContent = 'Kaydet';
  cancelButton.type = 'button';
  cancelButton.className = 'session-rename-cancel';
  cancelButton.textContent = 'İptal';

  status.id = `${editorId}-status`;
  status.className = 'session-rename-status';
  status.setAttribute('role', 'alert');
  status.setAttribute('aria-live', 'polite');

  actions.append(saveButton, cancelButton);
  form.append(label, input, actions, status);
  host.textContent = '';
  host.classList.add('session-rename-host-active');
  host.appendChild(form);

  let finished = false;
  let saving = false;

  const finish = (saved, shouldRestoreFocus = true) => {
    if (finished) return;
    finished = true;
    if (activeEditor?.form === form) activeEditor = null;
    host.classList.remove('session-rename-host-active');
    if (form.isConnected) {
      host.textContent = saved || originalText;
    }
    if (typeof onFinish === 'function') onFinish({ saved: Boolean(saved) });
    if (shouldRestoreFocus) {
      restoreFocus(typeof resolveFocusTarget === 'function' ? resolveFocusTarget : trigger);
    }
  };

  const cancel = (shouldRestoreFocus = true) => finish('', shouldRestoreFocus);

  const submitRename = async (event) => {
    event.preventDefault();
    if (saving) return;

    const nextTitle = input.value.trim();
    if (!nextTitle) {
      status.textContent = 'Sohbet adı boş bırakılamaz.';
      input.setAttribute('aria-invalid', 'true');
      input.focus();
      return;
    }
    if (nextTitle === (currentTitle || '').trim()) {
      finish('');
      return;
    }

    saving = true;
    input.removeAttribute('aria-invalid');
    status.textContent = '';
    input.disabled = true;
    saveButton.disabled = true;
    cancelButton.disabled = true;
    try {
      await onSave(nextTitle);
      finish(nextTitle);
    } catch {
      saving = false;
      input.disabled = false;
      saveButton.disabled = false;
      cancelButton.disabled = false;
      status.textContent = 'Sohbet yeniden adlandırılamadı. Tekrar dene.';
      input.focus();
      input.select();
    }
  };

  form.addEventListener('submit', submitRename);
  cancelButton.addEventListener('click', cancel);
  input.addEventListener('keydown', async (event) => {
    if (event.key === 'Enter') {
      await submitRename(event);
      return;
    }
    if (event.key === 'Escape') {
      event.preventDefault();
      cancel();
    }
  });

  activeEditor = { host, form, input, cancel };
  input.focus();
  input.select();
  return activeEditor;
}
