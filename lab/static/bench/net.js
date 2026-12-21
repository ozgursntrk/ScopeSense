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
  if (unit === 'F') return `${+(v * 1e6).toPrecision(3)} µF`;
  if ((unit === 'Ω' || unit === 'Hz') && Math.abs(v) >= 1000) return `${+(v / 1000).toPrecision(3)} k${unit}`;
  return `${+Number(v).toPrecision(3)} ${unit}`.trim();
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
  if (res.ok && res.headers.get('content-type')?.startsWith('audio/')) return res.blob();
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
