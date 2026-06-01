// Shared OAuth sign-in modals and flows (Admin + /setup chat)

const API_BASE = window.location.origin;

let _manifestMap = {};
let _callbackModalInit = false;
let _deviceModalInit = false;
let _devicePollTimer = null;
let _defaultOnConnected = null;

function el(id) { return document.getElementById(id); }

export function setOAuthOnConnected(fn) {
  _defaultOnConnected = typeof fn === 'function' ? fn : null;
}

export function getOAuthManifestMap() {
  return _manifestMap;
}

export async function fetchOAuthProviders(refresh = false) {
  if (!refresh && Object.keys(_manifestMap).length > 0) {
    return Object.values(_manifestMap);
  }
  const res = await fetch(`${API_BASE}/api/oauth/providers`, { credentials: 'same-origin' });
  if (!res.ok) throw new Error('Failed to load OAuth providers');
  const list = await res.json();
  _manifestMap = {};
  (list || []).forEach(m => { if (m && m.id) _manifestMap[m.id] = m; });
  return list || [];
}

export async function ensureOAuthEndpoint(providerId) {
  const existing = await fetch(`${API_BASE}/api/model-endpoints`, { credentials: 'same-origin' })
    .then(r => r.json()).catch(() => []);
  const ep = (existing || []).find(e => e.auth_type === providerId);
  if (ep) return ep.id;
  const man = _manifestMap[providerId] || {};
  const fd = new FormData();
  fd.append('name', man.display_name || providerId);
  const res = await fetch(
    `${API_BASE}/api/model-endpoints/oauth/${encodeURIComponent(providerId)}`,
    { method: 'POST', body: fd, credentials: 'same-origin' },
  );
  const d = await res.json();
  if (!res.ok) throw new Error(d.detail || 'Failed to create OAuth endpoint');
  return d.id;
}

/** Map chat/setup aliases to registered provider ids. */
export function resolveOAuthProviderId(input) {
  const raw = (input || '').trim().toLowerCase().replace(/\s+/g, '');
  const aliases = {
    codex: 'codex_oauth',
    chatgpt: 'codex_oauth',
    chatgptcodex: 'codex_oauth',
    copilot: 'copilot_oauth',
    github: 'copilot_oauth',
    githubcopilot: 'copilot_oauth',
  };
  const id = aliases[raw];
  return id && _manifestMap[id] ? id : (id || null);
}

export function setupOAuthAliasesForGuide() {
  return ['codex', 'copilot'];
}

async function _onConnected(providerId, email) {
  const label = (_manifestMap[providerId] || {}).display_name || providerId;
  try {
    document.dispatchEvent(new CustomEvent('odysseus:oauth-connected', {
      detail: { providerId, email, displayName: label },
    }));
  } catch (_) { /* ignore */ }
  if (_defaultOnConnected) {
    await _defaultOnConnected(providerId, email);
  }
}

function _closeOAuthCallbackModal() {
  const modal = el('oauth-callback-modal');
  if (modal) modal.classList.add('hidden');
}

function _setOAuthCallbackStatus(text, waiting) {
  const statusEl = el('oauth-callback-modal-status');
  const textEl = el('oauth-callback-modal-status-text');
  if (textEl) textEl.textContent = text || '';
  if (statusEl) statusEl.classList.toggle('is-waiting', !!waiting);
}

function _setOAuthCallbackSteps(activeIndex) {
  const steps = el('oauth-callback-modal')?.querySelectorAll('.oauth-callback-steps .oauth-device-step');
  steps?.forEach((step, i) => {
    step.classList.toggle('oauth-device-step-active', i <= activeIndex);
  });
}

function _initOAuthCallbackModal() {
  if (_callbackModalInit) return;
  _callbackModalInit = true;
  const modal = el('oauth-callback-modal');
  const input = el('oauth-callback-modal-input');
  const errEl = el('oauth-callback-modal-error');
  const connectBtn = el('oauth-callback-modal-connect');
  const close = () => _closeOAuthCallbackModal();

  el('oauth-callback-modal-close')?.addEventListener('click', close);
  el('oauth-callback-modal-cancel')?.addEventListener('click', close);
  modal?.addEventListener('click', (e) => { if (e.target === modal) close(); });

  el('oauth-callback-modal-open')?.addEventListener('click', () => {
    const authUrl = modal?.dataset.authUrl || '';
    if (authUrl) window.open(authUrl, '_blank', 'noopener,noreferrer');
    _setOAuthCallbackSteps(0);
    _setOAuthCallbackStatus('Finish sign-in in the browser, then paste the callback URL.', false);
  });

  input?.addEventListener('input', () => {
    const hasUrl = !!(input.value || '').trim();
    if (hasUrl) {
      _setOAuthCallbackSteps(2);
      _setOAuthCallbackStatus('Click Connect to finish.', false);
    } else {
      _setOAuthCallbackSteps(1);
      _setOAuthCallbackStatus('Paste the callback URL when sign-in finishes.', false);
    }
    if (errEl) { errEl.textContent = ''; errEl.classList.add('hidden'); }
  });

  connectBtn?.addEventListener('click', async () => {
    const providerId = modal?.dataset.providerId || '';
    const epId = modal?.dataset.epId || '';
    const callbackUrl = (input?.value || '').trim();
    if (!providerId || !epId) return;
    if (errEl) { errEl.textContent = ''; errEl.classList.add('hidden'); }
    if (!callbackUrl) {
      if (errEl) {
        errEl.textContent = 'Paste the callback URL from your browser.';
        errEl.classList.remove('hidden');
      }
      _setOAuthCallbackSteps(1);
      _setOAuthCallbackStatus('Paste the full callback URL from the address bar.', false);
      return;
    }
    connectBtn.disabled = true;
    _setOAuthCallbackSteps(2);
    _setOAuthCallbackStatus('Connecting…', true);
    try {
      const res = await fetch(`/api/oauth/${providerId}/exchange/${epId}`, {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ callback_url: callbackUrl }),
      });
      const d = await res.json();
      if (!res.ok) throw new Error(d.detail || 'Connect failed');
      close();
      await _onConnected(providerId, d.email);
    } catch (e) {
      if (errEl) {
        errEl.textContent = e.message || 'Connect failed';
        errEl.classList.remove('hidden');
      }
      _setOAuthCallbackStatus('Connection failed — check the URL and try again.', false);
    }
    connectBtn.disabled = false;
  });
}

function _stopOAuthDevicePoll() {
  if (_devicePollTimer) {
    clearTimeout(_devicePollTimer);
    _devicePollTimer = null;
  }
}

function _closeOAuthDeviceModal() {
  _stopOAuthDevicePoll();
  const modal = el('oauth-device-modal');
  if (modal) modal.classList.add('hidden');
}

function _setOAuthDeviceStatus(text, waiting) {
  const statusEl = el('oauth-device-modal-status');
  const textEl = el('oauth-device-modal-status-text');
  if (textEl) textEl.textContent = text || '';
  if (statusEl) statusEl.classList.toggle('is-waiting', !!waiting);
}

function _initOAuthDeviceModal() {
  if (_deviceModalInit) return;
  _deviceModalInit = true;
  const modal = el('oauth-device-modal');
  const close = () => _closeOAuthDeviceModal();
  el('oauth-device-modal-close')?.addEventListener('click', close);
  el('oauth-device-modal-cancel')?.addEventListener('click', close);
  modal?.addEventListener('click', (e) => { if (e.target === modal) close(); });

  el('oauth-device-modal-copy')?.addEventListener('click', async () => {
    const code = (el('oauth-device-modal-code')?.textContent || '').trim();
    if (!code) return;
    try {
      await navigator.clipboard.writeText(code);
      _setOAuthDeviceStatus('Code copied to clipboard.', false);
    } catch (_) {
      _setOAuthDeviceStatus('Could not copy — select and copy the code manually.', false);
    }
  });

  el('oauth-device-modal-open')?.addEventListener('click', () => {
    const uri = modal?.dataset.verificationUriComplete
      || modal?.dataset.verificationUri
      || 'https://github.com/login/device';
    window.open(uri, '_blank', 'noopener,noreferrer');
    const providerId = modal?.dataset.providerId || '';
    const epId = modal?.dataset.epId || '';
    const state = modal?.dataset.state || '';
    const interval = parseInt(modal?.dataset.interval || '5', 10);
    _setOAuthDeviceStatus('Waiting for authorization on GitHub…', true);
    document.querySelectorAll('.oauth-device-step').forEach((step, i) => {
      step.classList.toggle('oauth-device-step-active', i >= 1);
    });
    if (providerId && epId && state && !modal?.dataset.pollingStarted) {
      modal.dataset.pollingStarted = '1';
      _scheduleOAuthDevicePoll(providerId, epId, state, interval);
    }
  });
}

function _scheduleOAuthDevicePoll(providerId, epId, state, intervalSec) {
  _stopOAuthDevicePoll();
  const ms = Math.max(2, intervalSec || 5) * 1000;
  _devicePollTimer = setTimeout(() => _pollOAuthDevice(providerId, epId, state, intervalSec), ms);
}

async function _pollOAuthDevice(providerId, epId, state, intervalSec) {
  const modal = el('oauth-device-modal');
  if (!modal || modal.classList.contains('hidden')) return;
  const errEl = el('oauth-device-modal-error');
  try {
    const res = await fetch(`/api/oauth/${providerId}/poll/${epId}`, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ state }),
    });
    const d = await res.json().catch(() => ({}));
    if (d.pending) {
      _setOAuthDeviceStatus('Waiting for authorization on GitHub…', true);
      _scheduleOAuthDevicePoll(providerId, epId, state, d.interval || intervalSec);
      return;
    }
    if (d.ok) {
      _closeOAuthDeviceModal();
      await _onConnected(providerId, d.email);
      return;
    }
    const detail = d.detail || d.message || '';
    const terminal = res.status === 410 || res.status === 400;
    if (terminal) throw new Error(detail || 'Authorization failed');
    if (errEl) {
      errEl.textContent = detail || `Retrying (${res.status})…`;
      errEl.classList.remove('hidden');
    }
    _setOAuthDeviceStatus('Still waiting — retrying…', true);
    _scheduleOAuthDevicePoll(providerId, epId, state, intervalSec);
  } catch (e) {
    const msg = e.message || 'Authorization failed';
    const retryable = /fetch|network|timeout|retry/i.test(msg) || msg.includes('Retrying');
    if (retryable && modal?.dataset.pollingStarted) {
      if (errEl) {
        errEl.textContent = msg;
        errEl.classList.remove('hidden');
      }
      _setOAuthDeviceStatus('Connection issue — retrying…', true);
      _scheduleOAuthDevicePoll(providerId, epId, state, intervalSec);
      return;
    }
    if (errEl) {
      errEl.textContent = msg;
      errEl.classList.remove('hidden');
    }
    _setOAuthDeviceStatus('', false);
    _stopOAuthDevicePoll();
  }
}

function _openOAuthDeviceModal(providerId, epId, { state, verification_uri, verification_uri_complete, user_code, interval }) {
  _initOAuthDeviceModal();
  const modal = el('oauth-device-modal');
  const hint = el('oauth-device-modal-hint');
  const codeEl = el('oauth-device-modal-code');
  const errEl = el('oauth-device-modal-error');
  const title = el('oauth-device-modal-title');
  if (!modal) return;
  const label = (_manifestMap[providerId] || {}).display_name || providerId;
  modal.dataset.providerId = providerId;
  modal.dataset.epId = epId;
  modal.dataset.state = state || '';
  modal.dataset.verificationUri = verification_uri || 'https://github.com/login/device';
  modal.dataset.verificationUriComplete = verification_uri_complete
    || (user_code && verification_uri
      ? `${verification_uri}${verification_uri.includes('?') ? '&' : '?'}user_code=${encodeURIComponent(user_code)}`
      : verification_uri || 'https://github.com/login/device');
  modal.dataset.interval = String(interval || 5);
  delete modal.dataset.pollingStarted;
  if (title) title.textContent = label;
  if (hint) {
    hint.textContent = 'Copy the code if you need it, then open GitHub — your code will already be filled in.';
  }
  if (codeEl) codeEl.textContent = user_code || '—';
  if (errEl) { errEl.textContent = ''; errEl.classList.add('hidden'); }
  document.querySelectorAll('.oauth-device-step').forEach((step, i) => {
    step.classList.toggle('oauth-device-step-active', i === 0);
  });
  _setOAuthDeviceStatus('Copy the code above, then open GitHub when ready.', false);
  modal.classList.remove('hidden');
}

function _openOAuthCallbackModal(providerId, epId, { auth_url } = {}) {
  _initOAuthCallbackModal();
  const modal = el('oauth-callback-modal');
  const hint = el('oauth-callback-modal-hint');
  const input = el('oauth-callback-modal-input');
  const errEl = el('oauth-callback-modal-error');
  const title = el('oauth-callback-modal-title');
  const openBtn = el('oauth-callback-modal-open');
  if (!modal) return;
  const label = (_manifestMap[providerId] || {}).display_name || providerId;
  modal.dataset.providerId = providerId;
  modal.dataset.epId = epId;
  modal.dataset.authUrl = auth_url || '';
  if (title) title.textContent = label;
  if (hint) {
    hint.textContent = 'A sign-in page should have opened in your browser. When it redirects, copy the full URL from the address bar and paste it below.';
  }
  if (openBtn) openBtn.textContent = providerId === 'codex_oauth' ? 'Open ChatGPT sign-in' : 'Open sign-in page';
  if (input) input.value = '';
  if (errEl) { errEl.textContent = ''; errEl.classList.add('hidden'); }
  _setOAuthCallbackSteps(0);
  _setOAuthCallbackStatus('Finish sign-in in the browser, then paste the callback URL.', false);
  modal.classList.remove('hidden');
  input?.focus();
}

export function initOAuthModals() {
  _initOAuthCallbackModal();
  _initOAuthDeviceModal();
}

/**
 * Start OAuth sign-in for a provider (creates endpoint if needed).
 * @returns {Promise<{ok: boolean, error?: string}>}
 */
export async function startOAuthProvider(providerId, epId = null) {
  try {
    await fetchOAuthProviders();
    if (!_manifestMap[providerId]) {
      return { ok: false, error: 'Unknown OAuth provider' };
    }
    const id = epId || await ensureOAuthEndpoint(providerId);
    const returnUrl = `${window.location.origin}${window.location.pathname}`;
    const res = await fetch(`/api/oauth/${providerId}/start/${id}`, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ return_url: returnUrl }),
    });
    const d = await res.json();
    if (!res.ok) {
      const detail = d.detail || 'Failed to start sign-in';
      if (res.status === 403) {
        return { ok: false, error: 'OAuth sign-in requires admin access. Use Admin → Services → OAuth, or ask an administrator.' };
      }
      return { ok: false, error: detail };
    }
    if (d.flow_type === 'device') {
      _openOAuthDeviceModal(providerId, id, {
        state: d.state,
        verification_uri: d.verification_uri,
        verification_uri_complete: d.verification_uri_complete,
        user_code: d.user_code,
        interval: d.interval,
      });
      return { ok: true, flow: 'device' };
    }
    if (d.auth_url) {
      window.open(d.auth_url, '_blank', 'noopener,noreferrer');
    }
    _openOAuthCallbackModal(providerId, id, { auth_url: d.auth_url });
    return { ok: true, flow: 'authorization_code' };
  } catch (e) {
    return { ok: false, error: e.message || 'Sign-in failed' };
  }
}
