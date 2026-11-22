// API 클라이언트. ?mock=1 일 때만 mock.js 픽스처로 응답한다(기본값은 항상 실제 서버).
const params = new URLSearchParams(location.search);
export const IS_MOCK = params.get('mock') === '1';
let mockModule = null;
async function mock() {
  if (!mockModule) mockModule = await import('./mock.js');
  return mockModule;
}

export class ApiError extends Error {
  constructor(status, message, body) {
    super(message);
    this.status = status;
    this.body = body || {};
  }
}

function messageFor(status, body) {
  if (body && typeof body.error === 'string' && body.error) return body.error;
  if (body && typeof body.detail === 'string' && body.detail && body.detail !== 'Not Found') return body.detail;
  if (body && Array.isArray(body.detail)) return '입력한 내용을 확인해 주세요.';
  if (status === 404) return '아직 서버에 준비되지 않았거나 찾을 수 없는 항목입니다.';
  if (status === 401) return '로그인이 필요합니다.';
  if (status === 403) return '접근 권한이 없습니다.';
  if (status === 409) return '지금은 처리할 수 없는 상태입니다.';
  if (status === 413) return '파일이 너무 큽니다.';
  if (status >= 500) return `서버에서 오류가 났습니다 (${status}). 잠시 후 다시 시도해 주세요.`;
  if (status === 0) return '서버에 연결할 수 없습니다. 네트워크를 확인해 주세요.';
  return `요청을 처리하지 못했습니다 (${status}).`;
}

// 팀 도메인(u1-6.skala-us.com)의 /api 는 팀원 백엔드가 쓰므로, 실제 요청은 /ptssam-api 로 보낸다.
// 서버는 /ptssam-api/* 를 /api/* 로 받아 처리한다(web_demo._ApiAliasMiddleware). 화면 코드는 계속 '/api/...' 로 쓴다.
const wire = (url) => (url.startsWith('/api/') ? '/ptssam-api/' + url.slice(5) : url);

function onUnauthorized(url) {
  if (!url.startsWith('/api/auth/')) window.dispatchEvent(new CustomEvent('pt:unauthorized'));
}

// JSON 응답 요청. opts: {json, form, signal, allow:[202,...]}
export async function api(method, url, opts = {}) {
  let status, body;
  if (IS_MOCK) {
    ({ status, body } = await (await mock()).handle(method, url, opts));
  } else {
    const init = { method, headers: {}, signal: opts.signal, credentials: 'same-origin' };
    if (opts.json !== undefined) { init.headers['Content-Type'] = 'application/json'; init.body = JSON.stringify(opts.json); }
    else if (opts.form) init.body = opts.form;
    let res;
    try { res = await fetch(wire(url), init); }
    catch (e) {
      if (e.name === 'AbortError') throw e;
      throw new ApiError(0, messageFor(0), {});
    }
    status = res.status;
    const text = await res.text();
    try { body = text ? JSON.parse(text) : {}; } catch { body = { error: status >= 400 ? '' : undefined, raw: text }; }
  }
  if (status === 401) onUnauthorized(url);
  if (status >= 400) throw new ApiError(status, messageFor(status, body), body);
  return { status, body };
}

export const get = async (url, opts) => (await api('GET', url, opts)).body;
export const post = async (url, json, opts = {}) => (await api('POST', url, { ...opts, json })).body;
export const postForm = async (url, form, opts = {}) => (await api('POST', url, { ...opts, form })).body;
export const del = async (url) => (await api('DELETE', url)).body;
export const put = async (url, json, opts = {}) => (await api('PUT', url, { ...opts, json })).body;
export const patch = async (url, json, opts = {}) => (await api('PATCH', url, { ...opts, json })).body;

// 업로드 진행률이 필요한 multipart 요청(XHR)
export function upload(method, url, form, onProgress) {
  if (IS_MOCK) return mock().then((m) => m.upload(method, url, form, onProgress));
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open(method, wire(url));
    xhr.withCredentials = true;
    xhr.upload.onprogress = (e) => { if (e.lengthComputable && onProgress) onProgress(e.loaded / e.total); };
    xhr.onload = () => {
      let body = {};
      try { body = xhr.responseText ? JSON.parse(xhr.responseText) : {}; } catch { body = {}; }
      if (xhr.status === 401) onUnauthorized(url);
      if (xhr.status >= 400) reject(new ApiError(xhr.status, messageFor(xhr.status, body), body));
      else resolve(body);
    };
    xhr.onerror = () => reject(new ApiError(0, messageFor(0), {}));
    xhr.send(form);
  });
}

// 바이너리(TTS·녹음) 요청
export async function blob(method, url, form) {
  if (IS_MOCK) return (await mock()).blob(method, url, form);
  let res;
  try { res = await fetch(wire(url), { method, body: form, credentials: 'same-origin' }); }
  catch { throw new ApiError(0, messageFor(0), {}); }
  if (!res.ok) {
    const text = await res.text().catch(() => '');
    let body = {};
    try { body = JSON.parse(text); } catch { body = { error: text.slice(0, 200) }; }
    if (res.status === 401) onUnauthorized(url);
    throw new ApiError(res.status, messageFor(res.status, body), body);
  }
  return res.blob();
}

export const enc = encodeURIComponent;
