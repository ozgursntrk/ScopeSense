// Talking to the server, and a few helpers everybody uses.

export const el = (html) => {
  const t = document.createElement('template');
  t.innerHTML = html.trim();
  return t.content.firstElementChild;
};
const MAP = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
export const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => MAP[c]);
export const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
export const wait = (ms) => new Promise((r) => setTimeout(r, ms));
export const calm = () => matchMedia('(prefers-reduced-motion: reduce)').matches;

export function nice(v, unit = '') {
  const steps = { F: [[1e-6, 'µ'], [1e-9, 'n'], [1e-12, 'p']], H: [[1, ''], [1e-3, 'm'], [1e-6, 'µ']], Ω: [[1e6, 'M'], [1e3, 'k']], Hz: [[1e6, 'M'], [1e3, 'k']] }[unit];
  const [size, prefix] = steps?.find(([s]) => Math.abs(v) >= s * 0.9995) || [1, ''];
  return `${+(v / size).toPrecision(3)} ${prefix}${unit}`.trim();
}

let account = JSON.parse(sessionStorage.getItem('account') || 'null');
export const who = () => account;
export function signOut() {
  account = null;
  sessionStorage.removeItem('account');
}

export async function call(path, body) {
  const headers = account ? { Authorization: `Bearer ${account.token}` } : {};
  const form = body instanceof FormData;
  if (body && !form) headers['Content-Type'] = 'application/json';
  let res;
  try {
    res = await fetch(`/api/${path}/`, {
      method: body ? 'POST' : 'GET', headers, body: body && !form ? JSON.stringify(body) : body,
    });
  } catch {
    throw Error('The ScopeSense server is not answering. Check that its window is still open.');
  }
  if (res.status === 401 && account) {
    signOut();
    dispatchEvent(new Event('signed-out'));
    throw Error('Your session ended. Sign in again.');
  }
  if (res.ok && /^(audio\/|application\/pdf)/.test(res.headers.get('content-type') || '')) return res.blob();
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw Error(data.detail || 'That did not work. Try again.');
  return data;
}

export async function signIn(username, password) {
  account = await call('login', { username, password });
  sessionStorage.setItem('account', JSON.stringify(account));
  return account;
}

let timer;
export function notify(text) {
  const n = document.getElementById('note');
  n.textContent = text;
  n.classList.add('on');
  clearTimeout(timer);
  timer = setTimeout(() => n.classList.remove('on'), 4200);
}
