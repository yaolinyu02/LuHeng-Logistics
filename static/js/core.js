/* 路衡 · 物流调度管理系统 —— 核心前端基础（无框架、无外部依赖） */
(function () {
  'use strict';
  const App = window.App = {
    user: null, meta: null, csrf: null, views: {}, actions: {}, forms: {}, route: null,
    state: { alerts: [], renderSeq: 0, booted: false },
  };
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const esc = v => String(v == null ? '' : v).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  App.$ = $; App.$$ = $$; App.esc = esc;

  /* ---------- 图标 ---------- */
  const ICONS = {
    dashboard: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
    orders: '<path d="M8 4h8M8 9h8M8 14h5"/><rect x="4" y="3" width="16" height="18" rx="2"/>',
    dispatch: '<path d="M3 6h11v10H3zM14 9h4l3 4v3h-7z"/><circle cx="7" cy="18" r="2"/><circle cx="17" cy="18" r="2"/>',
    tracking: '<path d="M12 21s7-6.2 7-12a7 7 0 1 0-14 0c0 5.8 7 12 7 12z"/><circle cx="12" cy="9" r="2.3"/>',
    factory: '<path d="M3 21V10l6 3V9l6 4V5h6v16zM7 17h1M12 17h1M17 17h1"/>',
    drivers: '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4.4 3.6-7 8-7s8 2.6 8 7"/>',
    vehicles: '<path d="M2 7h12v10H2zM14 10h4l3 4v3h-7z"/><circle cx="6" cy="18" r="2"/><circle cx="17" cy="18" r="2"/>',
    users: '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M19 8v6M22 11h-6"/>',
    reports: '<path d="M4 20V11M10 20V4M16 20v-7M22 20H2"/>',
    audit: '<path d="M8 6h12M8 12h12M8 18h12"/><circle cx="4" cy="6" r="1"/><circle cx="4" cy="12" r="1"/><circle cx="4" cy="18" r="1"/>',
    backup: '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v7c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 12v7c0 1.7 3.6 3 8 3s8-1.3 8-3v-7"/>',
    settings: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.9-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.2a1.7 1.7 0 0 0-1-1.5 1.7 1.7 0 0 0-1.9.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.9 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.2a1.7 1.7 0 0 0 1.5-1 1.7 1.7 0 0 0-.3-1.9l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.9.3 1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.2a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.9-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.9 1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.2a1.7 1.7 0 0 0-1.4 1z"/>',
  };
  App.icon = (name, extra = '') => `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" ${extra}>${ICONS[name] || ICONS.orders}</svg>`;
  App.brandMark = () => '<svg viewBox="0 0 48 48" fill="none"><path d="M7 31L19 12h10L17 31z" fill="currentColor" opacity=".95"/><path d="M22 31l12-19h8L30 31z" fill="currentColor" opacity=".65"/><path d="M3 38h42" stroke="currentColor" stroke-width="3.5" stroke-linecap="round"/></svg>';

  /* ---------- 格式化 ---------- */
  const TZ = 'Asia/Shanghai';
  const dtf = new Intl.DateTimeFormat('zh-CN', { timeZone: TZ, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
  const partsOf = d => { const r = {}; dtf.formatToParts(d).forEach(p => { if (p.type !== 'literal') r[p.type] = p.value; }); return r; };
  App.fmtDT = (v, withYear = false) => {
    if (!v) return '—';
    if (/^\d{4}-\d{2}-\d{2}$/.test(String(v))) return withYear ? v : v.slice(5).replace('-', '月') + '日';
    const d = new Date(v); if (isNaN(d)) return String(v);
    const p = partsOf(d); if (!withYear && p.year === String(new Date().getFullYear())) return `${p.month}-${p.day} ${p.hour}:${p.minute}`;
    return `${p.year}-${p.month}-${p.day} ${p.hour}:${p.minute}`;
  };
  App.fmtFull = v => { if (!v) return '—'; if (/^\d{4}-\d{2}-\d{2}$/.test(String(v))) return v; const d = new Date(v); if (isNaN(d)) return String(v); const p = partsOf(d); return `${p.year}-${p.month}-${p.day} ${p.hour}:${p.minute}:${String(d.getUTCSeconds()).padStart(2, '0')}`; };
  App.fmtDate = v => { if (!v) return '—'; const d = new Date(v); if (isNaN(d)) return String(v).slice(0, 10); const p = partsOf(d); return `${p.year}-${p.month}-${p.day}`; };
  App.fmtTime = v => { if (!v) return '—'; const d = new Date(v); if (isNaN(d)) return ''; const p = partsOf(d); return `${p.hour}:${p.minute}`; };
  App.toInput = (v, fallbackNow = false) => {
    if (!v) v = fallbackNow ? new Date() : null; if (!v) return ''; const d = new Date(v); if (isNaN(d)) return '';
    const p = partsOf(d); return `${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}`;
  };
  App.ago = v => {
    if (!v) return '暂无记录'; const d = new Date(v); if (isNaN(d)) return '';
    const mins = Math.floor((Date.now() - d.getTime()) / 60000);
    if (mins < 0) { const fm = Math.abs(mins); return fm < 60 ? `${fm} 分钟后` : `${Math.round(fm / 60)} 小时后`; }
    if (mins < 1) return '刚刚'; if (mins < 60) return `${mins} 分钟前`; if (mins < 1440) return `${Math.floor(mins / 60)} 小时前`; return `${Math.floor(mins / 1440)} 天前`;
  };
  App.hoursSince = v => v ? Math.max(0, (Date.now() - new Date(v).getTime()) / 3600000) : null;
  App.fmtWeight = kg => kg == null ? '—' : (Number(kg) >= 1000 ? (Number(kg) / 1000).toLocaleString('zh-CN', { maximumFractionDigits: 2 }) + ' 吨' : Number(kg) + ' 千克');
  App.fmtNum = (n, fallback = '0') => n == null || n === '' ? fallback : (typeof n === 'number' ? n.toLocaleString('zh-CN', { maximumFractionDigits: 2 }) : esc(n));
  App.money = (n) => {
    const v = Number(n);
    if (!Number.isFinite(v)) return '—';
    return (v < 0 ? '-¥' : '¥') + Math.abs(v).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  };
  App.todayInput = (offsetDays = 0) => App.toInput(new Date(Date.now() + offsetDays * 864e5));
  App.startOfDayISO = (offsetDays = 0) => { const p = partsOf(new Date(Date.now() + offsetDays * 864e5)); return `${p.year}-${p.month}-${p.day}`; };
  App.roleLabel = r => ({ general_manager: '调度总经理', dispatcher: '调度业务员' }[r] || r || '—');
  App.statusLabel = s => App.meta && App.meta.shipment_status ? (App.meta.shipment_status[s] || s) : s;
  App.bodyTypeLabel = b => ({ box: '厢式', high_fence: '高栏', flatbed: '平板', stake: '栏板', other: '其他' }[b] || (App.meta && App.meta.body_types && App.meta.body_types[b]) || b || '—');
  App.categoryLabel = c => ({ internal: '内部专职', partner: '合作司机' }[c] || c || '—');
  App.isManager = () => App.user && App.user.role === 'general_manager';
  App.isDriver = () => false;
  App.isDispatcher = () => App.user && App.user.role === 'dispatcher';
  App.roleTone = r => ({ general_manager: 'violet', dispatcher: 'blue' }[r] || 'gray');

  const STATUS_TONES = {
    pending_dispatch: 'amber', pending_confirmation: 'violet', assigned: 'blue', loaded: 'blue', in_transit: 'teal',
    arrived: 'teal', completed: 'green', cancelled: 'gray', exception: 'red',
    accepted: 'blue', rejected: 'red', replaced: 'gray', cancelled_assign: 'gray', pending: 'amber',
    normal: 'green', delayed: 'amber', offline: 'gray',
  };
  App.tone = (s, fallback = 'gray') => STATUS_TONES[s] || ({ '待调度': 'amber', '待司机确认': 'violet', '已派车': 'blue', '已装货': 'blue', '运输中': 'teal', '已到达卸货地': 'teal', '已签收': 'green', '已完成': 'green', '已取消': 'gray', '运输异常': 'red' }[s] || fallback);
  App.badge = (text, tone = 'gray', plain = false) => `<span class="badge ${tone} ${plain ? 'plain' : ''}">${esc(text)}</span>`;
  App.statusBadge = s => App.badge(App.statusLabel(s), App.tone(s));
  App.availBadge = d => {
    if (!d) return '';
    const status = d.derived_status || d.availability_status || d.availability || '';
    const map = { available: ['空闲', 'green'], busy: ['任务占用中', 'teal'], unavailable: ['暂不可接单', 'amber'], disabled: ['已停用', 'gray'] };
    const pair = map[status] || [d.derived_status_label || status || '未知', 'gray'];
    const task = d.active_tasks && d.active_tasks[0];
    return App.badge(pair[0] + (task && task.shipment_no ? ' · ' + task.shipment_no : (d.binding && d.binding.plate_no ? ' · ' + d.binding.plate_no : '')), pair[1]);
  };
  App.vehicleStatusBadge = v => {
    if (!v) return ''; const s = v.derived_status || v.availability_status || v.status || '';
    const map = { available: ['空闲', 'green'], busy: ['占用中', 'teal'], maintenance: ['维修保养', 'amber'], unavailable: ['停用', 'gray'], disabled: ['已停用', 'gray'], in_use: ['占用中', 'teal'] };
    const pair = map[s] || [v.derived_status_label || s || '未知', 'gray'];
    const task = v.active_tasks && v.active_tasks[0];
    return App.badge(pair[0] + (task && task.shipment_no ? ' · ' + task.shipment_no : ''), pair[1]);
  };
  App.option = (value, label, selected) => `<option value="${esc(value)}" ${String(value) === String(selected ?? '') ? 'selected' : ''}>${esc(label)}</option>`;
  App.options = (arr, selected, placeholder) => (placeholder ? `<option value="">${esc(placeholder)}</option>` : '') + (arr || []).map(x => Array.isArray(x) ? App.option(x[0], x[1], selected) : App.option(x.value, x.label, selected)).join('');
  App.short = (s, n = 24) => { s = String(s || ''); return s.length > n ? s.slice(0, n) + '…' : s; };
  App.loadingHTML = (n = 4) => `<div class="skeleton-row" aria-label="正在加载">${'<div class="skeleton"></div>'.repeat(n)}</div>`;
  App.emptyHTML = (title, desc = '', icon = '◇') => `<div class="empty"><span class="empty-ico">${icon}</span><b>${esc(title)}</b>${desc ? esc(desc) : ''}</div>`;
  App.errorHTML = msg => `<div class="error-box">加载失败：${esc(msg)}</div>`;

  /* ---------- 网络 ---------- */
  let probing = false;
  function monitorConnection() {
    const status = $('#connection-status');
    if (!status || probing) return;
    probing = true;
    status.hidden = false;
    status.textContent = '主机连接中断，正在重新连接。未确认的操作不会自动提交。';
    let delay = 1500;
    async function check() {
      try {
        const res = await fetch('/api/health', { cache: 'no-store', signal: AbortSignal.timeout(4000) });
        const info = await res.json();
        if (!res.ok || info.status !== 'ok' || info.app !== '物流调度管理系统') throw Error();
      } catch {
        delay = Math.min(15000, delay * 2);
        setTimeout(check, delay);
        return;
      }
      probing = false;
      status.hidden = true;
      if ($('#retry-connect')) { location.reload(); return; }
      App.toast('已重新连接主机', 'success');
      if ($('#view [data-offline-view]') && !$('#modal-root > *')) App.render();
    }
    setTimeout(check, delay);
  }

  async function api(path, options = {}) {
    const method = options.method || 'GET';
    const headers = Object.assign({ 'Accept': 'application/json' }, options.headers || {});
    let body;
    if (options.rawBody !== undefined) { body = options.rawBody; if (!(body instanceof Blob) && typeof body === 'string') { headers['Content-Type'] = 'application/json'; } }
    else if (options.body instanceof FormData) { body = options.body; }
    else if (options.body !== undefined) { headers['Content-Type'] = 'application/json'; body = JSON.stringify(options.body); }
    if (App.csrf && method !== 'GET' && method !== 'HEAD') headers['X-CSRF-Token'] = App.csrf;
    const read = method === 'GET' || method === 'HEAD';
    const timeout = path.startsWith('/api/backups') ? 300000 : (read ? 15000 : 45000);
    let resp, data;
    try {
      resp = await fetch(path, { method, headers, body, credentials: 'same-origin',
        cache: 'no-store', signal: AbortSignal.timeout(timeout) });
      if (options.responseType === 'blob' && resp.ok) return await resp.blob();
      if (resp.headers.get('content-type')?.includes('application/json')) data = await resp.json();
    } catch (cause) {
      monitorConnection();
      const error = new Error(read ? '无法连接主机服务，恢复后将重新加载页面。'
        : '主机响应中断，操作结果尚未确认。请先核对记录，避免重复提交。');
      error.offline = true;
      throw error;
    }
    if (resp.ok && (!data || typeof data !== 'object' || Array.isArray(data))) {
      throw new Error('主机响应格式异常，请核对主机地址及操作记录。');
    }
    if (!resp.ok || (data && data.ok === false)) {
      let msg = data && data.error ? (typeof data.error === 'string' ? data.error : data.error.message) : '';
      if (!msg && resp.status === 401) msg = '登录已失效，请重新登录。';
      if (!msg && resp.status === 403) msg = '当前账号没有执行此操作的权限。';
      if (!msg) msg = `请求失败（${resp.status}）`;
      const err = new Error(msg); err.status = resp.status; err.code = data && data.error && data.error.code; err.details = data && data.error && data.error.details;
      if (resp.status === 401 && !options.noAuthRedirect && !path.startsWith('/api/auth/login') && !path.startsWith('/api/auth/me')) { App.logoutLocal('登录已失效，请重新登录。'); }
      throw err;
    }
    return data;
  }
  App.api = api;

  /* ---------- Toast / Modal / Confirm ---------- */
  App.toast = (msg, type = 'info', ms = 3400) => {
    const root = $('#toasts'); if (!root) return; const el = document.createElement('div'); el.className = `toast ${type}`;
    el.innerHTML = `<span>${type === 'success' ? '✓' : type === 'error' ? '!' : type === 'warning' ? '!' : 'i'}</span><div>${esc(msg)}</div>`;
    root.appendChild(el); setTimeout(() => { el.style.opacity = '0'; el.style.transform = 'translateY(-5px)'; setTimeout(() => el.remove(), 200); }, ms);
  };
  let confirmResolver = null;
  App.modalStack = [];
  App.openModal = function ({ title = '', subtitle = '', html = '', footer = '', size = '', onClose = null, dismissible = true }) {
    const root = $('#modal-root'); root.innerHTML = '';
    root.innerHTML = `<div class="modal-overlay" data-modal-overlay><div class="modal ${size}" role="dialog" aria-modal="true" aria-label="${esc(title)}">
      <div class="modal-header"><div><h3>${esc(title)}</h3>${subtitle ? `<p>${esc(subtitle)}</p>` : ''}</div><button type="button" class="modal-close" data-action="modal-close" aria-label="关闭">×</button></div>
      <div class="modal-body">${html}</div>${footer ? `<div class="modal-footer">${footer}</div>` : ''}</div></div>`;
    App.modalStack = [{ onClose, dismissible }];
    const overlay = $('[data-modal-overlay]', root);
    overlay.addEventListener('mousedown', e => { if (e.target === overlay && dismissible) App.closeModal(); });
    const first = root.querySelector('input:not([type=hidden]):not([type=checkbox]):not([type=radio]),select,textarea'); setTimeout(() => { if (first) first.focus(); }, 40);
    return root.querySelector('.modal');
  };
  App.closeModal = function (force = false) {
    const root = $('#modal-root'); if (!root.firstElementChild) return; const item = App.modalStack[App.modalStack.length - 1];
    if (item && item.dismissible === false && !force) return;
    root.innerHTML = ''; App.modalStack = []; if (item && item.onClose) { try { item.onClose(); } catch (e) { /* noop */ } }
  };
  App.confirm = function ({ title = '请确认', message = '', confirmText = '确认', cancelText = '取消', danger = false } = {}) {
    return new Promise(resolve => {
      if (confirmResolver) { const r = confirmResolver; confirmResolver = null; r(false); }
      confirmResolver = resolve;
      App.openModal({ title, size: 'sm', html: `<div style="font-size:14px;line-height:1.9;color:var(--text-2)">${message}</div>`, footer: `<button type="button" class="btn" data-action="confirm-result" data-value="0">${esc(cancelText)}</button><button type="button" class="btn ${danger ? 'danger solid' : 'primary'}" data-action="confirm-result" data-value="1">${esc(confirmText)}</button>`, onClose: () => { if (confirmResolver) { const r = confirmResolver; confirmResolver = null; r(false); } } });
    });
  };
  App.actions['confirm-result'] = el => {
    // Detach first: dismissing the dialog without choosing resolves it as cancelled.
    const resolve = confirmResolver;
    confirmResolver = null;
    App.closeModal(true);
    if (resolve) resolve(el.dataset.value === '1');
  };
  App.actions['modal-close'] = () => App.closeModal();
  App.closeTopModal = () => App.closeModal();

  /* ---------- 全局事件委托 ---------- */
  document.addEventListener('click', async e => {
    const el = e.target.closest('[data-action]'); if (!el) return;
    const action = el.dataset.action;
    const fn = App.actions[action]; if (!fn) { console.warn('未注册操作', action); return; }
    if (el.tagName === 'A' && el.getAttribute('href') && el.getAttribute('href').startsWith('#') && !el.dataset.keepHash) { /* allow navigation */ }
    if (el.disabled) return;
    const oldDisabled = el.disabled; if (el.tagName === 'BUTTON' && !el.dataset.noBusy) { el.disabled = true; el.dataset.busy = '1'; }
    try { await fn(el, e); }
    catch (err) { if (err && err.message) App.toast(err.message, 'error', 5200); else console.error(err); }
    finally { if (!document.body.contains(el)) return; if (el.tagName === 'BUTTON' && !el.dataset.noBusy) { el.disabled = oldDisabled; delete el.dataset.busy; } }
  });
  document.addEventListener('submit', async e => {
    const form = e.target.closest('form[data-form]'); if (!form) return; e.preventDefault();
    const fn = App.forms[form.dataset.form]; if (!fn) { App.toast('未注册的表单提交处理。', 'error'); return; }
    const submitter = e.submitter || form.querySelector('[type=submit]'); const errBox = form.querySelector('[data-form-error]');
    if (errBox) errBox.innerHTML = '';
    if (form.dataset.saving) return;
    form.dataset.saving = '1';
    const btns = Array.from(form.elements).filter(el => el.type === 'submit' && !el.disabled);
    btns.forEach(b => b.disabled = true);
    try { await fn(form, submitter, new FormData(form)); }
    catch (err) {
      const msg = err && err.message ? err.message : '操作失败，请重试。';
      if (errBox) { errBox.innerHTML = `<div class="error-box">${esc(msg)}</div>`; errBox.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); }
      else App.toast(msg, 'error', 5200);
    }
    finally { delete form.dataset.saving; if (document.body.contains(form)) btns.forEach(b => b.disabled = false); }
  });
  document.addEventListener('change', async e => {
    const el = e.target.closest('[data-change]'); if (!el) return; const fn = App.actions[el.dataset.change]; if (!fn) return;
    try { await fn(el, e); } catch (err) { App.toast(err.message || '操作失败', 'error'); }
  });
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && $('#modal-root').firstElementChild) { App.closeModal(); } });

  /* ---------- 登录 / 首次引导 ---------- */
  function authMarkup(mode) {
    const setup = mode === 'setup';
    return `<div class="auth-art">
      <div class="auth-brand"><span class="brand-mark">${App.brandMark()}</span><span>路衡 · 物流调度</span></div>
      <div class="auth-hero"><div class="kicker">${setup ? 'WELCOME · 首次启用' : 'SMART LOGISTICS · 智慧调度'}</div>
        <h1>${setup ? '让每一程运输<br>都有条不紊' : '让每一票货物<br>都准时抵达'}</h1>
        <p>${setup ? '只需创建总经理账号，即可开始搭建工厂、司机与车辆档案，开启数字化调度。' : '从工厂订单到派车、在途跟踪与异常预警，一套系统连接调度、司机与管理层。'}</p></div>
      <div class="auth-points"><div><b>一屏</b><span>全局掌握运输进度</span></div><div><b>智能</b><span>匹配司机与车辆</span></div><div><b>协同</b><span>局域网多端实时共享</span></div></div>
    </div>
    <div class="auth-panel"><div class="auth-box">
      <h2>${setup ? '创建总经理账号' : '欢迎回来'}</h2>
      <p class="lead">${setup ? '首次使用，请设置系统最高权限账号。创建后即可进入系统。' : '登录你的工作账号，开始今天的调度工作。'}</p>
      <form id="auth-form" data-auth-form autocomplete="off">
        <div data-auth-error></div>
        ${setup ? `<div class="field"><label>姓名</label><input name="name" type="text" maxlength="30" placeholder="例如：周明远" required></div>` : ''}
        <div class="field"><label>登录账号</label><input name="username" type="text" maxlength="40" placeholder="请输入账号" autocomplete="username" required value="${setup ? 'admin' : ''}"></div>
        <div class="field"><label>密码</label><input name="password" type="password" placeholder="${setup ? '至少 8 位，字母与数字组合' : '请输入密码'}" autocomplete="${setup ? 'new-password' : 'current-password'}" required></div>
        ${setup ? `<div class="field"><label>确认密码</label><input name="confirm_password" type="password" placeholder="再次输入密码" autocomplete="new-password" required></div>` : ''}
        <button class="btn primary" type="submit">${setup ? '创建账号并进入系统' : '登录系统'}</button>
      </form>
      ${setup ? '' : `<div class="demo-box"><h4>演示账号（点击填入）</h4>
        <button type="button" class="demo-account" data-demo-user="admin" data-demo-pass="Admin@123456"><span>总经理 · 周明远</span><code>admin</code></button>
        <button type="button" class="demo-account" data-demo-user="chenlin" data-demo-pass="Dispatch@123"><span>调度员 · 陈琳</span><code>chenlin</code></button>
        <button type="button" class="demo-account" data-demo-user="zhouyu" data-demo-pass="Dispatch@123"><span>调度员 · 周瑜</span><code>zhouyu</code></button>
      </div>`}
      <div class="auth-foot">${setup ? '账号创建后，其他调度员账号由总经理在「账号与权限」中创建。' : '本系统数据集中存储于主机，请使用分配给你的账号登录。<br>如忘记密码，请联系调度总经理重置。'}</div>
    </div></div>`;
  }
  App.showAuth = function (mode = 'login', notice = '') {
    App.user = null; App.csrf = null; App.state.booted = false;
    const screen = $('#auth-screen'); screen.classList.remove('hidden'); $('#app-shell').classList.add('hidden'); $('#modal-root').innerHTML = ''; App.modalStack = [];
    screen.innerHTML = authMarkup(mode);
    if (notice) { const box = $('[data-auth-error]', screen); if (box) box.innerHTML = `<div class="error-box">${esc(notice)}</div>`; }
    const form = $('#auth-form', screen);
    $$('[data-demo-user]', screen).forEach(btn => btn.addEventListener('click', () => { form.username.value = btn.dataset.demoUser; form.password.value = btn.dataset.demoPass; form.password.focus(); }));
    form.addEventListener('submit', async e => {
      e.preventDefault(); const box = $('[data-auth-error]', screen); box.innerHTML = '';
      const btn = form.querySelector('button[type=submit]'); const fd = new FormData(form); const old = btn.textContent; btn.disabled = true; btn.textContent = '请稍候…';
      try {
        if (mode === 'setup') {
          if ((fd.get('password') || '').length < 8) throw new Error('密码至少需要 8 位。');
          if (fd.get('password') !== fd.get('confirm_password')) throw new Error('两次输入的密码不一致。');
          await api('/api/bootstrap', { method: 'POST', body: { username: fd.get('username'), display_name: fd.get('name'), password: fd.get('password') }, noAuthRedirect: true });
          const login = await api('/api/auth/login', { method: 'POST', body: { username: fd.get('username'), password: fd.get('password') }, noAuthRedirect: true });
          await App.enter(login);
        } else {
          const login = await api('/api/auth/login', { method: 'POST', body: { username: fd.get('username'), password: fd.get('password') }, noAuthRedirect: true });
          await App.enter(login);
        }
      } catch (err) { box.innerHTML = `<div class="error-box">${esc(err.message || '操作失败')}</div>`; }
      finally { if (document.body.contains(btn)) { btn.disabled = false; btn.textContent = old; } }
    });
  };
  App.logoutLocal = function (notice = '') {
    App.user = null; App.csrf = null; App.state.booted = false;
    if (location.hash && location.hash !== '#/dashboard') history.replaceState(null, '', location.pathname + location.search);
    App.showAuth('login', notice);
  };
  App.enter = async function (login) {
    if (!login || !login.csrf_token || !login.user) throw new Error('登录响应异常，请重试。');
    App.user = login.user; App.csrf = login.csrf_token;
    await App.afterAuth();
  };
  App.afterAuth = async function () {
    try {
      const meta = await api('/api/meta'); App.meta = meta.meta || meta;
    } catch (e) { App.toast(e.message, 'error'); }
    App.state.booted = true;
    $('#auth-screen').classList.add('hidden'); $('#app-shell').classList.remove('hidden'); $('#auth-screen').innerHTML = '';
    App.renderChrome(); App.bindShell();
    const defaultRoute = 'dashboard';
    if (!App.views[defaultRoute]) {
      // 首次进入或登录后回到默认首页
      if (!location.hash) location.hash = '#/' + defaultRoute;
    }
    App.loadAlertBadge();
    App.handleRoute();
  };
  function parseHash() {
    const raw = (location.hash || '#/dashboard').replace(/^#\/?/, '') || 'dashboard'; const [path, qs = ''] = raw.split('?');
    return { name: path.split('/')[0] || 'dashboard', params: Object.fromEntries(new URLSearchParams(qs)) };
  }
  App.parseHash = parseHash;
  App.pager = function (d, action = 'page-change') {
    if (!(d.pages > 1)) return '';
    const btn = (page, text) => `<button type="button" class="btn small" data-action="${action}" data-page="${page}" ${page < 1 || page > d.pages || page === d.page ? 'disabled' : ''}>${text}</button>`;
    return `<div class="toolbar">${btn(1,'首页')}${btn(d.page-1,'上一页')}<span>第 ${d.page} / ${d.pages} 页 · 共 ${d.total} 条</span>${btn(d.page+1,'下一页')}${btn(d.pages,'末页')}</div>`;
  };
  App.actions['page-change'] = el => {
    const {name,params} = parseHash();
    App.navigate(name, {...params, page: el.dataset.page});
  };
  App.navigate = function (route, params = {}) {
    const q = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== '' && v != null)).toString();
    const target = '#/' + route + (q ? '?' + q : '');
    if (location.hash === target) App.handleRoute(true); else location.hash = target;
  };

  const NAV = {
    general_manager: [
      { label: '工作', items: [['dashboard', '工作台', 'dashboard'], ['orders', '订单管理', 'orders'], ['dispatch', '调度任务', 'dispatch'], ['tracking', '物流跟踪与监督', 'tracking']] },
      { label: '资源管理', items: [['factories', '工厂管理', 'factory'], ['drivers', '司机管理', 'drivers'], ['vehicles', '车辆管理', 'vehicles'], ['templates', '车型参数字典', 'vehicles']] },
      { label: '运营与系统', items: [['reports', '报表与统计', 'reports'], ['users', '账号与权限', 'users'], ['audit', '操作日志', 'audit'], ['backups', '数据备份与恢复', 'backup'], ['settings', '系统设置', 'settings']] },
    ],
    dispatcher: [
      { label: '日常调度', items: [['dashboard', '工作台', 'dashboard'], ['orders', '订单管理', 'orders'], ['dispatch', '调度任务', 'dispatch'], ['tracking', '物流跟踪', 'tracking']] },
      { label: '资源与统计', items: [['factories', '我的工厂', 'factory'], ['drivers', '司机池', 'drivers'], ['vehicles', '车辆池', 'vehicles'], ['templates', '车型参数', 'vehicles'], ['reports', '我的报表', 'reports']] },
    ],
  };
  App.roleTitles = {};
  App.renderChrome = function () {
    const u = App.user; if (!u) return;
    const role = u.role || 'dispatcher';
    $('#user-name').textContent = u.display_name || u.username; $('#user-role').textContent = App.roleLabel(role);
    $('#user-avatar').textContent = (u.display_name || u.username || '?').slice(0, 1);
    const groups = NAV[role] || NAV.dispatcher;
    $('#sidebar-nav').innerHTML = groups.map(g => `<div class="nav-group"><div class="nav-label">${esc(g.label)}</div>${g.items.map(([key, label, icon]) => `<button type="button" class="nav-item" data-nav="${key}" data-action="nav">${App.icon(icon, 'class="nav-ico"')}<span>${esc(label)}</span></button>`).join('')}</div>`).join('');
  };
  App.actions.nav = el => { App.navigate(el.dataset.nav); $('#sidebar').classList.remove('open'); };
  App.updateNav = function () {
    const { name } = parseHash(); $$('#sidebar-nav [data-nav]').forEach(b => b.classList.toggle('active', b.dataset.nav === name || (name === 'driver-tasks' && b.dataset.nav === 'driver-tasks')));
  };
  const TITLES = { dashboard: '工作台', orders: '订单管理', 'order-detail': '订单详情', dispatch: '调度任务', tracking: '物流跟踪与监督', factories: '工厂管理', drivers: '司机管理', vehicles: '车辆管理', templates: '车型参数字典', reports: '报表与统计', users: '账号与权限', audit: '操作日志', backups: '数据备份与恢复', settings: '系统设置', 'driver-tasks': '我的运输任务' };
  App.setTopbar = function (name, params) {
    const n = (App.user && App.user.role === 'dispatcher') ? ({ factories: '我的工厂', reports: '我的报表' }[name] || TITLES[name]) : TITLES[name] || '路衡';
    $('#page-title').textContent = n; $('#page-eyebrow').textContent = App.user.role === 'general_manager' ? 'DISPATCH COMMAND CENTER' : 'SCHEDULING WORKSPACE';
    document.title = `${n} · 路衡物流调度`;
    App.updateNav();
  };
  App.bindShell = function () {
    if (App.state.shellBound) return; App.state.shellBound = true;
    $('#menu-toggle').addEventListener('click', () => $('#sidebar').classList.toggle('open'));
    $('#user-menu-btn').addEventListener('click', e => { e.stopPropagation(); $('#user-menu').classList.toggle('hidden'); });
    document.addEventListener('click', e => { if (!e.target.closest('#user-menu') && !e.target.closest('#user-menu-btn')) $('#user-menu').classList.add('hidden'); });
    $('#user-menu').addEventListener('click', async e => {
      const btn = e.target.closest('[data-user-action]'); if (!btn) return; const act = btn.dataset.userAction; $('#user-menu').classList.add('hidden');
      if (act === 'password') App.openPasswordModal();
      else if (act === 'logout' || act === 'switch') {
        try { await api('/api/auth/logout', { method: 'POST', body: {} }); } catch (e) { /* ignore */ }
        App.logoutLocal(act === 'switch' ? '已退出，请使用其他账号登录。' : '');
      }
    });
    $('#refresh-btn').addEventListener('click', () => App.handleRoute(true));
    $('#alert-bell').addEventListener('click', () => App.navigate('tracking', { tab: 'alerts' }));
    window.addEventListener('hashchange', () => App.handleRoute());
    setInterval(() => { if (App.state.booted) App.loadAlertBadge(); }, 60000);
    App.updateClock && App.updateClock();
  };
  App.loadAlertBadge = async function () {
    if (!App.user || App.isDriver()) { $('#alert-badge').classList.add('hidden'); return; }
    try {
      const data = await api('/api/alerts');
      const alerts = data.alerts || (Array.isArray(data) ? data : []); App.state.alerts = alerts;
      const n = data.total != null ? data.total : alerts.length;
      const badge = $('#alert-badge'); badge.textContent = n > 99 ? '99+' : n; badge.classList.toggle('hidden', !n);
    } catch (e) { /* 静默，避免登录后频繁报错 */ }
  };
  App.handleRoute = async function (force = false) {
    if (!App.state.booted) return;
    const route = parseHash(); if (!force && App.route && App.route.key === location.hash) return;
    App.route = { key: location.hash, name: route.name, params: route.params };
    let name = route.name; const role = App.user.role;
    if (role === 'driver' && name !== 'driver-tasks') name = 'driver-tasks';
    if (role !== 'driver' && name === 'driver-tasks') name = 'dashboard';
    if (role === 'dispatcher' && ['users', 'audit', 'backups', 'settings'].includes(name)) name = 'dashboard';
    if (role === 'manager' && name === 'driver-tasks') name = 'dashboard';
    App.route.name = name;
    App.setTopbar(name, route.params);
    const seq = ++App.state.renderSeq; const view = App.views[name] || App.views['dashboard'];
    const c = $('#view'); c.innerHTML = ''; c.scrollTop = 0;
    try {
      if (!view) { c.innerHTML = `<div class="page">${App.emptyHTML('页面尚未加载', '请稍后重试。')}</div>`; return; }
      await view(route.params, c, seq);
    } catch (err) {
      if (seq !== App.state.renderSeq) return;
      if (!err.offline) console.error(err);
      c.innerHTML = `<div class="page" ${err.offline ? 'data-offline-view' : ''}><div class="page-head"><div><h2>页面加载遇到问题</h2></div></div><div class="error-box">${esc(err.message || '未知错误')}</div><button class="btn primary" data-action="retry-view">重新加载</button></div>`;
    }
  };
  App.openPasswordModal = function () {
    App.openModal({ title: '修改登录密码', subtitle: '为了账号安全，请不要使用过于简单的密码。', html: `<form id="pwd-form" data-form="password"><div data-form-error></div>
      <div class="field mb-12"><label>当前密码</label><input type="password" name="current_password" autocomplete="current-password" required></div>
      <div class="field mb-12"><label>新密码</label><input type="password" name="new_password" autocomplete="new-password" placeholder="至少 8 位，建议包含字母与数字" required></div>
      <div class="field"><label>确认新密码</label><input type="password" name="confirm_password" autocomplete="new-password" required></div></form>`, footer: `<button class="btn" type="button" data-action="modal-close">取消</button><button class="btn primary" type="submit" form="pwd-form">确认修改</button>` });
  };
  App.forms.password = async (form, submitter, fd) => {
    if ((fd.get('new_password') || '').length < 8) throw new Error('新密码至少需要 8 位。');
    if (fd.get('new_password') !== fd.get('confirm_password')) throw new Error('两次输入的新密码不一致。');
    await api('/api/auth/change-password', { method: 'POST', body: { current_password: fd.get('current_password'), new_password: fd.get('new_password') } });
    App.closeModal(); App.toast('密码已修改，请牢记新密码。', 'success');
  };
  App.logout = function (notice) { App.logoutLocal(notice); };
  App.actions['retry-view'] = () => App.render();
  App.render = function () { return App.handleRoute(true); };

  /* ---------- 启动 ---------- */
  async function boot() {
    try {
      let me = null;
      try { me = await api('/api/auth/me', { noAuthRedirect: true }); } catch (e) { if (e.status !== 401) throw e; }
      if (me && me.user) {
        App.user = me.user; App.csrf = me.csrf_token || App.csrf;
        if (App.meta) { /* 已有 */ }
        await App.afterAuth();
      } else {
        let status = null;
        status = await api('/api/bootstrap/status', { noAuthRedirect: true });
        App.showAuth(status && status.needs_setup ? 'setup' : 'login');
      }
    } catch (err) {
      const screen = $('#auth-screen'); screen.classList.remove('hidden'); $('#app-shell').classList.add('hidden');
      screen.innerHTML = `<div style="margin:auto;max-width:460px;padding:30px;text-align:center"><div style="font-size:38px">◌</div><h2 style="margin:10px 0">暂时无法连接主机服务</h2><p style="color:var(--muted);line-height:1.8">${esc(err.message || '请检查网络连接后重试。')}</p><button class="btn primary" type="button" id="retry-connect">重新连接</button></div>`;
      const retry = $('#retry-connect'); if (retry) retry.addEventListener('click', () => location.reload());
    }
  }
  document.addEventListener('DOMContentLoaded', boot);
})();
