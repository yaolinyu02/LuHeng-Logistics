/* 路衡 · 业务主视图：工作台 / 订单 / 调度 / 物流 / 报表 */
(function () {
  'use strict';
  const A = window.App; if (!A) return;
  const e = A.esc, api = A.api, fmtDT = A.fmtDT, fmtFull = A.fmtFull, num = A.fmtNum, badge = A.badge, money = A.money;

  const DERIVED = {
    pending_dispatch: ['待调度', 'amber'], pending_confirmation: ['待司机确认', 'violet'], exception: ['运输异常', 'red'],
    in_progress: ['执行中', 'teal'], completed: ['已完成', 'green'], cancelled: ['已取消', 'gray'], partial: ['部分完成', 'blue'],
  };
  function derivedBadge(s) { const p = DERIVED[s] || [s || '—', 'gray']; return badge(p[0], p[1]); }
  function pageHead(title, desc, actions = '') {
    return `<div class="page-head"><div><h2>${e(title)}</h2><p>${e(desc)}</p></div><div class="page-actions">${actions}</div></div>`;
  }
  function kpi(label, value, sub, ico, tone = 'blue') {
    const colors = { blue: '#2563eb', teal: '#0d9488', amber: '#d97706', red: '#dc2626', violet: '#7c3aed', green: '#059669' };
    const bg = { blue: '#eaf2ff', teal: '#e3f7f3', amber: '#fff3dd', red: '#feeceb', violet: '#f1eaff', green: '#e4f7ee' }[tone];
    return `<div class="kpi" style="--kpi-bg:${bg};--kpi-color:${colors[tone]}"><div class="kpi-top"><span>${e(label)}</span><span class="kpi-ico">${ico}</span></div><div class="kpi-value">${value}</div><div class="kpi-sub">${sub}</div></div>`;
  }
  function person(id, name, meta = '') { return `<div class="row"><div class="avatar" style="width:31px;height:31px;font-size:12px">${e((name || '?').slice(0, 1))}</div><div><div class="table-main">${e(name || '—')}</div>${meta ? `<div class="table-sub">${e(meta)}</div>` : ''}</div></div>`; }
  function alertItem(a, forDash = false) {
    const critical = a.severity === 'critical';
    return `<div class="alert-item" style="${critical ? 'border-color:#f3c4c7;background:#fffafa' : ''}">
      <span class="alert-dot" style="${critical ? 'background:#e5484d;box-shadow:0 0 0 4px #ffe4e6' : ''}"></span>
      <div class="alert-body"><div class="alert-title"><strong>${e(a.shipment_no)}</strong>${critical ? badge('紧急', 'red') : badge('待跟进', 'amber')}<span class="small muted">${e(a.factory_name)} · ${e(a.driver_name || '未派车')}${a.vehicle_plate ? ' / ' + e(a.vehicle_plate) : ''}</span></div>
        <div class="alert-msg">${e(a.summary)}</div><div class="alert-meta">${e((a.origin || '') + ' → ' + (a.destination || ''))} · ${a.last_location_text ? '最新位置：' + e(a.last_location_text) : '暂无位置更新'}</div></div>
      <div class="actions"><button type="button" class="btn small" data-action="open-order" data-id="${a.order_id}">订单</button>${!forDash && ['assigned','loaded','in_transit','arrived','exception'].includes(a.status) ? `<button type="button" class="btn small primary" data-action="open-tracking" data-id="${a.shipment_id}" data-order="${a.order_id}">录入跟踪</button>` : ''}</div></div>`;
  }

  /* ================= 工作台 ================= */
  A.views.dashboard = async function (params, c, seq) {
    c.innerHTML = `<div class="page">${A.loadingHTML(6)}</div>`;
    const d = await api('/api/dashboard'); if (seq !== A.state.renderSeq) return;
    const k = d.counts, gm = A.isManager(), s = d.settings;
    const greet = new Date().getHours() < 12 ? '上午好' : new Date().getHours() < 18 ? '下午好' : '晚上好';
    const scopeDesc = gm ? '公司全局运输业务与调度监督' : '你名下工厂的订单、车辆和司机协同';
    c.innerHTML = `<div class="page">${pageHead(`${greet}，${A.user.display_name}`, `${scopeDesc} · 数据更新于 ${fmtDT(d.generated_at)}`, `<button type="button" class="btn" data-action="nav" data-nav="tracking">查看全部提醒</button>${gm ? '<button type="button" class="btn" data-action="nav" data-nav="reports">运营报表</button>' : ''}<button type="button" class="btn primary" data-action="new-order">＋ 登记运输订单</button>`)}
      <div class="kpi-grid">
        ${kpi('今日客户订单', num(k.today_orders), `今日拆分为 ${num(k.today_shipments)} 个运输任务`, '▤', 'blue')}
        ${kpi('待调度', num(k.pending_dispatch), k.unhandled ? `<span style="color:#b45309">${k.unhandled} 单超时未处理</span>` : '均处于处理时限内', '◷', 'amber')}
        ${kpi('待司机确认', num(k.pending_confirmation), k.pending_confirm_alert ? `<span style="color:#b45309">${k.pending_confirm_alert} 单待跟进</span>` : '等待电话确认后登记', '⌁', 'violet')}
        ${kpi('在途运输', num(k.in_transit), `已装货、运输中及已到达卸货地`, '➜', 'teal')}
        ${kpi('今日完成', num(k.completed_today), '已签收并释放司机车辆', '✓', 'green')}
        ${kpi('运输异常', num(k.exception), k.exception ? '请立即联系司机处置' : '当前无异常任务', '!', 'red')}
        ${kpi('超时未更新/未到达', num(k.stale + k.overdue - d.alerts.filter(a => a.types.includes('stale') && (a.types.includes('overdue_eta') || a.types.includes('deadline_missed'))).length), `阈值：${s.stale_hours} 小时未更新`, '◔', 'red')}
        ${gm ? kpi('工厂覆盖', `${num(k.total_factories - k.unassigned_factories)} / ${num(k.total_factories)}`, k.unassigned_factories ? `<span style="color:#b45309">${k.unassigned_factories} 家工厂未分配调度员</span>` : `${k.active_dispatchers} 位调度员 · 全部已分配`, '▦', 'violet') : kpi('我负责的工厂', num(k.my_factories), '仅可查看和操作名下工厂订单', '▦', 'violet')}
      </div>
      ${d.alert_total ? `<div class="warn-box mb-16"><b>监督提醒：</b>当前共有 ${d.alert_total} 个运输任务需要关注${k.stale ? `，其中 ${k.stale} 单长时间未更新物流` : ''}${k.overdue ? `，${k.overdue} 单已超预计到达或客户要求时间` : ''}。请及时电话联系司机并录入最新情况。</div>` : ''}
      <div class="grid-2">
        <div class="card"><div class="card-head"><h3>待处理提醒</h3><small>${d.alert_total ? `显示最紧急的 ${d.alerts.length} 条 / 共 ${d.alert_total} 条` : '全部正常'}</small></div>
          ${d.alerts.length ? `<div class="alert-list">${d.alerts.map(a => alertItem(a, true)).join('')}</div>` : A.emptyHTML('当前没有超时或异常提醒', '系统仍会按监督阈值持续监测。', '✓')}</div>
        <div class="stack">
          <div class="card"><div class="card-head"><h3>快捷入口</h3></div><div class="quick-grid">
            <button type="button" class="quick" data-action="new-order"><b>登记新订单</b><span>录入货物与装货要求，可稍后拆分多车</span></button>
            <button type="button" class="quick" data-action="nav" data-nav="dispatch"><b>调度任务</b><span>为待调度任务智能筛选并确认派车</span></button>
            <button type="button" class="quick" data-action="nav" data-nav="tracking"><b>物流跟踪</b><span>电话跟进后记录位置、状态和预计到达</span></button>
            <button type="button" class="quick" data-action="nav" data-nav="orders"><b>订单查询</b><span>检索历史订单、货物要求和完整时间线</span></button>
          </div></div>
          <div class="card"><div class="card-head"><h3>监督口径</h3><small>系统当前设置</small></div>
            <div class="stat-line"><span class="label">物流未更新阈值</span><span class="value">${s.stale_hours} 小时</span></div>
            <div class="stat-line"><span class="label">待调度超时阈值</span><span class="value">${s.pending_hours} 小时</span></div>
            <div class="stat-line"><span class="label">待司机确认跟进阈值</span><span class="value">${s.confirm_hours} 小时</span></div>
            <div class="stat-line"><span class="label">自动备份间隔</span><span class="value">每 ${s.backup_interval_hours} 小时</span></div>
            <div class="info-box mt-12">司机端与工厂端本版均不开放：司机接受、拒绝或无法接单由调度员电话确认后代为登记，操作日志会如实记录决定来源。</div></div>
        </div>
      </div>
      <div class="card mt-16"><div class="card-head"><h3>最近登记的订单</h3><button type="button" class="btn small" data-action="nav" data-nav="orders">全部订单 →</button></div>
        ${d.recent_orders.length ? `<div class="table-wrap"><table class="table"><thead><tr><th>订单号</th><th>工厂</th><th>路线</th><th>任务进度</th><th>客户运费 / 司机成本</th><th>毛利</th><th>登记人</th><th>登记时间</th><th></th></tr></thead><tbody>${d.recent_orders.map(o => orderRow(o)).join('')}</tbody></table></div>` : A.emptyHTML('还没有订单', '点击「登记运输订单」开始第一笔业务。')}</div>
    </div>`;
  };

  function orderRow(o) {
    const chips = Object.entries(o.status_counts || {}).filter(([k, v]) => v > 0 && k !== 'superseded').map(([k, v]) => A.badge(`${A.statusLabel(k)} ${v}`, A.tone(k))).join('');
    return `<tr><td><div class="order-no">${e(o.order_no)}</div>${o.has_split ? '<div class="table-sub">同一客户订单 · 多车执行</div>' : ''}</td><td><div class="table-main">${e(o.current_factory_name || o.factory_name_snapshot)}</div><div class="table-sub">${e(o.factory_code_snapshot)}</div></td><td class="nowrap"><div class="table-main">${e(o.origin)} → ${e(o.destination)}</div></td><td>${derivedBadge(o.derived_status)}<div class="small muted" style="margin-top:4px;white-space:nowrap">${o.progress_completed}/${o.progress_total} 车完成</div><div class="status-stack mt-8">${chips}</div></td><td class="nowrap"><div class="table-main">${money(o.customer_freight_yuan)}</div><div class="table-sub">司机成本 ${money(o.driver_freight_yuan)}</div></td><td class="nowrap"><b style="color:${o.gross_profit_cents < 0 ? '#b91c1c' : '#047857'}">${money(o.gross_profit_yuan)}</b></td><td>${e(o.creator_name)}</td><td class="nowrap">${fmtDT(o.created_at)}</td><td class="right"><button type="button" class="btn small" data-action="open-order" data-id="${o.id}">查看详情</button></td></tr>`;
  }

  /* ================= 订单列表 ================= */
  A.views.orders = async function (params, c, seq) {
    c.innerHTML = `<div class="page">${A.loadingHTML(5)}</div>`;
    const qs = new URLSearchParams(); ['status', 'q', 'factory_id'].forEach(k => { if (params[k]) qs.set(k, params[k]); });
    qs.set('page', params.page || 1);
    const [od, fd] = await Promise.all([api('/api/orders' + (qs.toString() ? '?' + qs : '')), api('/api/factories')]);
    if (seq !== A.state.renderSeq) return;
    const orders = od.orders, factories = fd.factories || [];
    const sts = ['pending_dispatch','pending_confirmation','assigned','loaded','in_transit','arrived','completed','exception','cancelled'];
    c.innerHTML = `<div class="page">${pageHead('订单管理', '一张客户订单可包含多个运输任务；对工厂只计一张客户订单，各车独立调度、独立跟踪。', '<button type="button" class="btn primary" data-action="new-order">＋ 登记运输订单</button>')}
      <form class="toolbar" data-form="orders-filter" id="orders-filter">
        <div class="search"><input name="q" value="${e(params.q || '')}" placeholder="搜索订单号、工厂、始发地、目的地"></div>
        <select name="status" class="filter-select"><option value="">全部状态</option>${sts.map(s => A.option(s, A.statusLabel(s), params.status)).join('')}</select>
        <select name="factory_id" class="filter-select"><option value="">${A.isManager() ? '全部工厂' : '我负责的工厂'}</option>${factories.map(f => A.option(f.id, f.name, params.factory_id)).join('')}</select>
        <button type="submit" class="btn primary">筛选</button><button type="button" class="btn" data-action="orders-reset">重置</button>
        <span class="small muted" style="margin-left:auto">共 ${od.total} 张客户订单</span>
      </form>
      ${A.pager(od)}<div class="card">${orders.length ? `<div class="table-wrap"><table class="table"><thead><tr><th>订单号</th><th>工厂</th><th>路线</th><th>进度与状态</th><th>客户运费 / 司机成本</th><th>毛利</th><th>登记人</th><th>登记时间</th><th></th></tr></thead><tbody>${orders.map(o => orderRow(o)).join('')}</tbody></table></div>` : A.emptyHTML('没有符合条件的订单', params.q || params.status || params.factory_id ? '请调整筛选条件后重试。' : '登记第一张运输订单后即可在此跟踪全流程。')}</div>
    </div>`;
  };
  A.forms['orders-filter'] = async (form, submitter, fd) => { A.navigate('orders', { q: fd.get('q') || '', status: fd.get('status') || '', factory_id: fd.get('factory_id') || '' }); };
  A.actions['orders-reset'] = () => A.navigate('orders');

  /* ================= 订单表单 ================= */
  function defaultTimes() { return { p1: A.toInput(new Date(Date.now() + 3600e3)), p2: A.toInput(new Date(Date.now() + 3 * 3600e3)), dl: A.toInput(new Date(Date.now() + 2 * 86400e3)) }; }
  A.actions['new-order'] = async () => { await openOrderForm(null); };
  A.actions['order-edit'] = async el => { await openOrderForm(JSON.parse(el.dataset.order || 'null')); };
  async function openOrderForm(order) {
    const [fd, rd] = await Promise.all([api('/api/factories'), api('/api/regions')]);
    const factories = (fd.factories || []).filter(f => f.active !== 0 && f.active !== false);
    const regions = rd.regions || [];
    if (!factories.length) { A.toast('请先由总经理建立合作工厂档案，并为您分配工厂。', 'warning', 5000); return; }
    const edit = !!order; const s = edit ? (order.shipments || [])[0] : null;
    const t = defaultTimes(); const pickup1 = edit ? A.toInput(order.pickup_start_at) : t.p1, pickup2 = edit ? A.toInput(order.pickup_end_at) : t.p2, deadline = edit ? A.toInput(order.delivery_deadline_at) : t.dl;
    const body = `<form id="order-form" data-form="order-save"><input type="hidden" name="revision" value="${edit ? order.revision : ''}"><input type="hidden" name="request_key" value="${Array.from(crypto.getRandomValues(new Uint32Array(4))).join('-')}"><input type="hidden" name="order_id" value="${edit ? order.id : ''}"><div data-form-error></div>
      <div class="form-section-title">运输需求</div><div class="form-grid">
        <div class="field span-2"><label>合作工厂<span class="req">*</span></label><select name="factory_id" ${edit ? 'disabled' : ''} required>${A.options(factories.map(f => [f.id, `${f.name}（${f.code}）`]), edit ? order.factory_id : (A.isDispatcher() && factories.length === 1 ? factories[0].id : ''), edit ? '' : '请选择工厂')}</select>${edit ? '<div class="hint">工厂与订单号由系统确定，不能修改。</div>' : '<div class="hint">订单号由「工厂代码-日期时间-序号」自动生成且全局唯一。</div>'}</div>
        <div class="field"><label>始发地<span class="req">*</span></label><input name="origin" maxlength="100" value="${e(edit ? order.origin : '')}" placeholder="例如：南京市江宁区" required></div>
        <div class="field"><label>目的地<span class="req">*</span></label><input name="destination" maxlength="100" value="${e(edit ? order.destination : '')}" placeholder="例如：北京市大兴区" required></div>
        <div class="field"><label>目的地常用区域</label><select name="destination_region_id"><option value="">不指定（仅影响推荐，不影响派车）</option>${regions.map(r => A.option(r.id, r.name, edit ? order.destination_region_id : '')).join('')}</select></div>
        <div class="field"><label>计划装货开始<span class="req">*</span></label><input type="datetime-local" name="pickup_start_at" value="${pickup1}" required></div>
        <div class="field"><label>计划装货结束<span class="req">*</span></label><input type="datetime-local" name="pickup_end_at" value="${pickup2}" required></div>
        <div class="field"><label>客户要求送达时间<span class="req">*</span></label><input type="datetime-local" name="delivery_deadline_at" value="${deadline}" required></div>
      </div>
      <div class="form-section"><div class="form-section-title">货物与车型要求</div><div class="form-grid">
        <div class="field"><label>货物名称<span class="req">*</span></label><input name="cargo_name" maxlength="80" value="${e(s ? s.cargo_name : '')}" placeholder="例如：精密数控部件" required></div>
        <div class="field"><label>货物说明</label><input name="cargo_description" maxlength="500" value="${e(s ? s.cargo_description : '')}" placeholder="包装、尺寸等补充信息"></div>
        <div class="field"><label>货物重量（千克）<span class="req">*</span></label><input type="number" name="weight_kg" min="0.1" max="120000" step="0.1" value="${s ? s.weight_kg : ''}" required></div>
        <div class="field"><label>货物体积（立方米）<span class="req">*</span></label><input type="number" name="volume_m3" min="0.01" max="600" step="0.01" value="${s ? s.volume_m3 : ''}" required></div>
        <div class="field"><label>最小车长要求（米）</label><input type="number" name="min_length_m" min="0" max="30" step="0.1" value="${s ? s.min_length_m : '4.2'}"></div>
        <div class="field"><label>要求厢体类型</label><select name="required_body_type"><option value="">不限（由车辆参数校验）</option>${['box','high_fence','flatbed','stake'].map(b => A.option(b, A.bodyTypeLabel(b), s ? s.required_body_type : '')).join('')}</select></div>
        <div class="span-2"><div class="checks-inline"><label class="check"><input type="checkbox" name="rain_sensitive" ${s && s.rain_sensitive ? 'checked' : ''}> 怕雨淋（须防雨）</label><label class="check"><input type="checkbox" name="shock_sensitive" ${s && s.shock_sensitive ? 'checked' : ''}> 怕震动（须减震/防震）</label><label class="check"><input type="checkbox" name="precision_sensitive" ${s && s.precision_sensitive ? 'checked' : ''}> 精密器械（须适合精密运输）</label><label class="check"><input type="checkbox" name="large_machinery" ${s && s.large_machinery ? 'checked' : ''}> 大型机械（须适合大型机械运输）</label></div></div>
        <div class="field span-2"><label>货物备注</label><textarea name="notes" rows="2" maxlength="500">${e(s ? s.notes : '')}</textarea></div>
        <div class="field span-2"><label>订单备注</label><textarea name="notes_order" rows="2" maxlength="1000">${e(edit ? order.notes : '')}</textarea></div>
      </div>
      <div class="form-section"><div class="form-section-title">价格约定（人民币）</div><div class="form-grid">
        <div class="field"><label>向工厂收取的合同运费（元）<span class="req">*</span></label><input type="number" name="customer_freight_yuan" min="0" max="99999999" step="0.01" value="${edit ? Number(order.customer_freight_yuan).toFixed(2) : ''}" placeholder="例如：18500.00" required><div class="hint">整张客户订单的合同运输收入；拆分多车时不重复计算。</div></div>
        <div class="field"><label>${edit ? '当前运输任务应付司机承运费（元）' : '应付司机承运费（元）'}<span class="req">*</span></label><input type="number" name="driver_freight_yuan" min="0" max="99999999" step="0.01" value="${edit ? Number(s.driver_freight_yuan).toFixed(2) : ''}" placeholder="例如：12000.00" required><div class="hint">与司机约定的单笔运输成本；派车、改派时可调整，历史金额保留。</div></div>
      </div></div>
      <div class="info-box mt-16">${edit ? '仅可修订尚未派过车、仍为待调度的订单；修订内容会写入时间线。' : '先登记整车运输需求。如一辆车无法运完，可在订单详情中使用「拆分为多车」，系统将生成 原订单号-1、原订单号-2… 的运输任务，对外仍只计一张客户订单。'}</div></form>`;
    A.openModal({ title: edit ? '修订运输订单' : '登记运输订单', subtitle: edit ? order.order_no : '填写起点、终点、货物与时间要求', size: 'lg', html: body, footer: `<button type="button" class="btn" data-action="modal-close">取消</button><button type="submit" form="order-form" class="btn primary">${edit ? '保存修订' : '登记并生成订单号'}</button>` });
  }
  A.forms['order-save'] = async (form, submitter, fd) => {
    const customerPrice = Number(fd.get('customer_freight_yuan')), driverPrice = Number(fd.get('driver_freight_yuan'));
    if (fd.get('customer_freight_yuan') === '' || fd.get('driver_freight_yuan') === '' || !Number.isFinite(customerPrice) || !Number.isFinite(driverPrice) || customerPrice < 0 || driverPrice < 0) throw new Error('请填写合法的非负人民币价格（最多两位小数）。');
    const payload = {
      factory_id: Number(fd.get('factory_id')), origin: fd.get('origin'), destination: fd.get('destination'), destination_region_id: fd.get('destination_region_id') || null,
      pickup_start_at: fd.get('pickup_start_at'), pickup_end_at: fd.get('pickup_end_at'), delivery_deadline_at: fd.get('delivery_deadline_at'), revision: fd.get('revision'), request_key: fd.get('request_key'), order_notes: fd.get('notes_order') || '',
      cargo_name: fd.get('cargo_name'), cargo_description: fd.get('cargo_description') || '', weight_kg: Number(fd.get('weight_kg')), volume_m3: Number(fd.get('volume_m3')), min_length_m: Number(fd.get('min_length_m') || 0), required_body_type: fd.get('required_body_type') || null,
      rain_sensitive: fd.get('rain_sensitive') === 'on', shock_sensitive: fd.get('shock_sensitive') === 'on', precision_sensitive: fd.get('precision_sensitive') === 'on', large_machinery: fd.get('large_machinery') === 'on', cargo_notes: fd.get('notes') || '',
      customer_freight_yuan: customerPrice, driver_freight_yuan: driverPrice,
    };
    const id = fd.get('order_id'); let res;
    if (id) {
      // The disabled factory selector is absent from FormData on edits.
      delete payload.factory_id;
      res = await api('/api/orders/' + id, { method: 'PUT', body: payload });
    }
    else { res = await api('/api/orders', { method: 'POST', body: payload }); }
    A.closeModal(); A.toast(id ? '订单已修订，历史已记录。' : `订单 ${res.order.order_no} 已登记。`, 'success'); A.navigate('order-detail', { id: res.order.id });
  };

  /* ================= 订单详情 ================= */
  A.actions['open-order'] = el => A.navigate('order-detail', { id: el.dataset.id });
  A.views['order-detail'] = async function (params, c, seq) {
    c.innerHTML = `<div class="page">${A.loadingHTML(6)}</div>`;
    const [od, dd] = await Promise.all([api('/api/orders/' + params.id), api('/api/drivers')]); if (seq !== A.state.renderSeq) return;
    const o = od.order; if (!o) throw new Error('订单不存在。'); window.__lastOrder = o;
    const phoneById = Object.fromEntries((dd.drivers || []).map(d => [d.id, d.phone]));
    const active = o.shipments.filter(s => !['cancelled','superseded'].includes(s.status));
    const chips = active.map(s => A.statusBadge(s.status)).join(' ');
    const canEdit = o.shipments.length === 1 && o.shipments[0].status === 'pending_dispatch' && !(o.shipments[0].assignments || []).length;
    const openForCancel = !o.shipments.some(s => s.started && !['completed','cancelled','superseded'].includes(s.status)) && !o.shipments.every(s => ['completed','cancelled','superseded'].includes(s.status));
    const marginText = Number(o.customer_freight_yuan) > 0 ? num(Number(o.gross_profit_yuan) * 100 / Number(o.customer_freight_yuan)) + '%' : '—';
    c.innerHTML = `<div class="page">
      <div class="row mb-12" style="justify-content:space-between;flex-wrap:wrap"><button type="button" class="btn small" data-action="nav" data-nav="orders">← 返回订单列表</button><div class="actions">${canEdit ? `<button type="button" class="btn" data-action="order-edit" data-order="${e(JSON.stringify(o))}">修订订单</button><button type="button" class="btn" data-action="order-split" data-id="${o.id}">拆分为多车</button>` : ''}${openForCancel ? `<button type="button" class="btn danger" data-action="order-cancel" data-id="${o.id}">取消订单</button>` : ''}</div></div>
      ${pageHead(o.order_no, `登记于 ${fmtFull(o.created_at)} · 登记人 ${o.creator_name} · 客户：${o.current_factory_name || o.factory_name_snapshot}`)}
      <div class="grid-2">
        <div class="card"><div class="card-head"><h3>运输需求</h3><div>${derivedBadge(o.derived_status)} ${o.has_split ? badge('一单多车', 'violet') : badge('单车任务', 'gray')} ${chips}</div></div>
          <dl class="info-list"><dt>运输路线</dt><dd><b>${e(o.origin)}</b> → <b>${e(o.destination)}</b>${o.destination_region_id ? ` <span class="muted">· ${e((A.meta.regions || []).find(r => r.id === o.destination_region_id)?.name || '已指定常用区域')}</span>` : ''}</dd>
            <dt>计划装货</dt><dd>${fmtFull(o.pickup_start_at)} 至 ${fmtFull(o.pickup_end_at)}</dd><dt>客户要求送达</dt><dd>${fmtFull(o.delivery_deadline_at)}</dd><dt>客户订单数</dt><dd>本记录计 <b>1 张客户订单</b>${o.has_split ? `，系统内拆分为 ${o.shipments.length} 个运输任务` : ''}；统计订单量时不按车辆数重复计算。</dd><dt>订单备注</dt><dd>${e(o.notes || '无')}</dd></dl></div>
        <div class="card"><div class="card-head"><h3>发货工厂</h3></div><dl class="info-list"><dt>工厂名称</dt><dd>${e(o.factory ? o.factory.name : '—')}</dd><dt>工厂代码</dt><dd class="mono">${e(o.factory_code_snapshot)}</dd><dt>联系人</dt><dd>${e(o.factory ? o.factory.contact_name : '—')} ${e(o.factory ? o.factory.contact_phone : '')}</dd><dt>取货地址</dt><dd>${e(o.factory ? `${o.factory.province || ''}${o.factory.city || ''}${o.factory.address || ''}` : '—')}</dd><dt>常运货物</dt><dd>${e(o.factory ? (o.factory.usual_cargo || '—') : '—')}</dd></dl></div>
      </div>
      <div class="card mt-16"><div class="card-head"><h3>运费与毛利</h3><small>合同口径 · 人民币 · 经营测算，非结算凭证</small></div>
        <div class="goods-grid"><div><div class="g-label">有效任务客户运费合计</div><div class="g-value">${money(o.customer_freight_yuan)}</div></div><div><div class="g-label">司机承运成本合计</div><div class="g-value">${money(o.driver_freight_yuan)}</div></div><div><div class="g-label">订单毛利（收入 − 成本）</div><div class="g-value" style="color:${o.gross_profit_cents < 0 ? '#b91c1c' : '#047857'}">${money(o.gross_profit_yuan)}</div></div><div><div class="g-label">毛利率（毛利 ÷ 收入）</div><div class="g-value">${marginText}</div></div></div>
        <div class="hint mt-8">整单合同运费 <b>${money(o.contract_freight_yuan)}</b> 在拆单时按车分配，各车分摊额之和等于合同金额。毛利只汇总尚未取消、未被替换的有效运输任务；某一车取消后，其客户收入与司机成本同时剔除，不会把整单收入继续算入。司机成本为当前有效任务的约定承运费，改派后以新方案为准。仅作经营测算，不作财务结算凭证。</div></div>
      <div class="mt-16"><div class="section-title">运输任务 <small>共 ${o.shipments.length} 个 · 每车独立派车与跟踪，历史改派记录不会删除</small></div>
        ${o.shipments.map((s, i) => shipmentCard(o, s, i, phoneById)).join('')}</div>
      <div class="grid-2 mt-16">
        <div class="card"><div class="card-head"><h3>物流更新历史</h3><small>${o.tracking.length} 条 · 仅追加不覆盖</small></div>${o.tracking.length ? `<div class="timeline">${o.tracking.map(t => `<div class="tl-item"><span class="tl-dot"></span><div><div class="tl-title">${A.statusBadge(t.status)} <span class="muted small">${e(t.shipment_no)}</span></div><div class="tl-detail">位置：${e(t.location_text)}${t.location_province || t.location_city ? `（${e((t.location_province || '') + (t.location_city || ''))}）` : ''}<br>预计到达：${fmtFull(t.eta_at)}${t.note ? `<br>备注：${e(t.note)}` : ''}</div><div class="tl-meta">${fmtFull(t.created_at)} · ${e(t.actor_name)}</div></div></div>`).join('')}</div>` : A.emptyHTML('暂无物流更新', '司机接受任务并开始运输后，可在此新增并保留每一次电话跟进的记录。')}</div>
        <div class="card"><div class="card-head"><h3>完整操作时间线</h3><small>${o.timeline.length} 条</small></div><div class="timeline">${o.timeline.map(t => `<div class="tl-item"><span class="tl-dot"></span><div><div class="tl-title">${e(t.title)}</div><div class="tl-detail">${e(t.detail)}</div><div class="tl-meta">${fmtFull(t.created_at)} · ${e(t.actor_name || '系统')}</div></div></div>`).join('')}</div></div>
      </div></div>`;
  };

  function shipmentCard(o, s, index, phoneById) {
    const a = s.active_assignment; const attrs = [];
    if (s.rain_sensitive) attrs.push('怕雨'); if (s.shock_sensitive) attrs.push('怕震'); if (s.precision_sensitive) attrs.push('精密'); if (s.large_machinery) attrs.push('大型机械');
    const canAssign = s.status === 'pending_dispatch';
    const canRespond = s.status === 'pending_confirmation' && a;
    const canTrack = ['assigned','loaded','in_transit','arrived','exception'].includes(s.status) && a;
    const canReassign = ['pending_confirmation','assigned','exception'].includes(s.status) && a;
    const canCancel = !s.started && !['completed','cancelled','superseded'].includes(s.status);
    let crew = '';
    if (a) { const phone = phoneById[a.driver_id] || '—'; crew = `<div class="info-box mt-12" style="display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap"><div><b>当前承运：${e(a.driver_name_snapshot || a.driver_name)}</b>（${e(A.categoryLabel(a.driver_category_snapshot || a.driver_category))}） · 电话 <b>${e(phone)}</b><br>车辆 <b>${e(a.vehicle_plate_snapshot)}</b>${a.vehicle_name_snapshot ? ' ' + e(a.vehicle_name_snapshot) : ''} · ${e(A.bodyTypeLabel(a.vehicle_body_type_snapshot))} ${num(a.vehicle_length_snapshot)} 米${a.is_temp_vehicle ? ' · ' + badge('临时换车', 'amber') : ''}${a.is_temp_vehicle ? `<br>临时换车原因：${e(a.vehicle_change_reason || '—')}` : ''}<br><span class="small muted">派车方案提交：${fmtFull(a.proposed_at)}${a.responded_at ? ' · 司机答复：' + fmtFull(a.responded_at) : ''}</span></div><div>${a.is_temp_vehicle ? '' : badge('固定绑定车辆', 'green')}</div></div>`; }
    else if (s.status === 'pending_confirmation' && !a) crew = `<div class="warn-box mt-12">任务已标记为待司机确认，但未找到有效派车记录，请联系管理员核查。</div>`;
    else crew = `<div class="info-box mt-12">${s.status === 'pending_dispatch' ? '尚未派车。请点击「推荐并派车」，系统先按硬性条件筛选，再由你确认。' : '当前没有有效的司机车辆占用记录。'}</div>`;
    const history = (s.assignments || []).map(x => `<div class="stat-line"><span>第 ${x.seq_no} 次 · ${e(x.driver_name_snapshot)} / ${e(x.vehicle_plate_snapshot)} <span class="small muted">${fmtDT(x.responded_at || x.proposed_at)}</span><div class="table-sub">当次约定司机承运费：${money(x.driver_freight_yuan)}</div></span><span>${badge(A.roleLabel(x.driver_category_snapshot) === x.driver_category_snapshot ? (x.driver_category_snapshot === 'internal' ? '内部' : '合作') : (x.driver_category_snapshot === 'internal' ? '内部' : '合作'), x.active ? 'teal' : 'gray')} ${badge(x.status_label || x.status, x.active ? 'blue' : (x.status === 'refused' || x.status === 'unable' ? 'amber' : 'gray'))}${x.response_reason ? `<div class="table-sub">司机反馈：${e(x.response_reason)}</div>` : ''}${x.active === 0 && x.release_reason && x.release_reason !== x.response_reason ? `<div class="table-sub">释放/改派原因：${e(x.release_reason)}</div>` : ''}</span></div>`).join('');
    return `<div class="task-card mb-12" style="margin-bottom:12px"><div class="task-top"><div><div class="route"><span class="order-no">${e(s.shipment_no)}</span><span class="arrow">｜</span>${e(s.cargo_name)} <span class="muted" style="font-weight:400">· ${e(o.origin)} → ${e(o.destination)}</span></div><div class="table-sub">${e(s.cargo_description || '无货物补充说明')}${s.notes ? ' · 备注：' + e(s.notes) : ''}</div></div><div>${A.statusBadge(s.status)}</div></div>
      <div class="goods-grid"><div><div class="g-label">重量 / 体积</div><div class="g-value">${A.fmtWeight(s.weight_kg)} · ${num(s.volume_m3)} m³</div></div><div><div class="g-label">车型要求</div><div class="g-value">≥ ${num(s.min_length_m)} 米 ${s.required_body_type ? A.bodyTypeLabel(s.required_body_type) : '不限厢体'}</div></div><div><div class="g-label">特殊要求</div><div class="g-value">${attrs.length ? attrs.map(x => `<span class="chip">${x}</span>`).join('') : '常规货物'}</div></div><div><div class="g-label">预计到达 / 最后更新</div><div class="g-value">${s.eta_at ? fmtDT(s.eta_at) : '未设置'} <span class="small muted" style="font-weight:400">${s.last_tracking_at ? '· 更新于 ' + fmtDT(s.last_tracking_at) : ''}</span></div></div></div>
      <div class="info-box mt-12"><b>本车客户运费 ${money(s.customer_freight_yuan)} − 司机承运费 ${money(s.driver_freight_yuan)} = 本车毛利 ${money(Number(s.customer_freight_yuan) - Number(s.driver_freight_yuan))}</b> <span class="muted small">${['cancelled','superseded'].includes(s.status) ? '该车已取消/替换，本车收入与成本均不计入订单汇总。' : '本车收入与司机成本均计入当前订单；派车或改派时可调整司机承运费。'}</span></div>
      ${s.last_location_text ? `<div class="small">最新位置：<b>${e(s.last_location_text)}</b></div>` : ''}${crew}
      ${(canAssign || canRespond || canTrack || canReassign || canCancel) ? `<div class="actions mt-12">${canAssign ? `<button type="button" class="btn primary" data-action="open-candidates" data-id="${s.id}" data-kind="assign">推荐并派车</button>` : ''}${canRespond ? `<button type="button" class="btn primary" data-action="open-respond" data-assignment="${a.id}" data-category="${e(a.driver_category_snapshot)}" data-driver="${e(a.driver_name_snapshot)}" data-phone="${e(phoneById[a.driver_id] || '')}" data-ship="${e(s.shipment_no)}">登记司机电话答复</button>` : ''}${canTrack ? `<button type="button" class="btn primary" data-action="open-tracking" data-id="${s.id}" data-order="${o.id}">录入物流跟踪</button>` : ''}${canReassign ? `<button type="button" class="btn" data-action="open-candidates" data-id="${s.id}" data-kind="reassign">改派</button>` : ''}${canCancel ? `<button type="button" class="btn danger" data-action="shipment-cancel" data-id="${s.id}" data-no="${e(s.shipment_no)}">取消该运输任务</button>` : ''}</div>` : ''}
      ${history ? `<details class="mt-12"><summary class="small muted" style="cursor:pointer">派车与答复历史（${s.assignments.length} 次，完整保留）</summary><div class="mt-8">${history}</div></details>` : ''}</div>`;
  }

  /* ================= 调度任务 ================= */
  A.views.dispatch = async function (params, c, seq) {
    c.innerHTML = `<div class="page">${A.loadingHTML(5)}</div>`;
    const qs = new URLSearchParams(); ['status', 'q'].forEach(k => { if (params[k]) qs.set(k, params[k]); });
    qs.set('page', params.page || 1);
    const [sd, fd] = await Promise.all([api('/api/shipments' + (qs.toString() ? '?' + qs : '')), api('/api/factories')]); if (seq !== A.state.renderSeq) return;
    const list = (sd.shipments || []); A.state.dispatchList = list;
    const awaiting = list.filter(s => ['pending_dispatch','pending_confirmation'].includes(s.status)).length;
    const active = list.filter(s => ['assigned','loaded','in_transit','arrived','exception'].includes(s.status)).length;
    c.innerHTML = `<div class="page">${pageHead('调度任务', '调度采用「系统按规则筛选推荐 + 调度员确认派车」。系统绝不未经确认自动派单；常跑区域与历史合作只影响推荐排序，不锁死人工调整。')}
      <div class="info-box mb-16"><b>电话确认流程：</b>① 选择待调度任务，查看推荐并确认派车 → ② 系统预留司机与车辆并进入「待司机确认」 → ③ 你电话联系司机 → ④ 登记司机答复。接受后为「已派车」；合作司机拒绝或内部司机确实无法接单须填写原因，随后释放占用并退回待调度，再另选人车。司机与车辆同一时段绝不允许重复占用。</div>
      <form class="toolbar" data-form="dispatch-filter" id="dispatch-filter"><div class="search"><input name="q" value="${e(params.q || '')}" placeholder="搜索运输单号、订单号、路线、货物、司机、车牌"></div>
        <select name="status" class="filter-select"><option value="">全部运输任务</option>${A.option('attention', '待调度 / 待确认 / 异常', params.status)}${A.option('pending_dispatch', '待调度', params.status)}${A.option('pending_confirmation', '待司机确认', params.status)}${A.option('assigned', '已派车', params.status)}${A.option('in_progress', '已装货/运输中/已到达', params.status)}${A.option('completed', '已完成', params.status)}${A.option('cancelled', '已取消', params.status)}</select>
        <button type="submit" class="btn primary">筛选</button><button type="button" class="btn" data-action="dispatch-reset">重置</button><span class="small muted" style="margin-left:auto">本页待调度/待确认 <b>${awaiting}</b> · 执行中 <b>${active}</b> · 当前显示 ${list.length} 条</span></form>
      ${A.pager(sd)}<div class="card">${list.length ? `<div class="table-wrap"><table class="table"><thead><tr><th>运输任务 / 客户订单</th><th>路线与货物</th><th>状态</th><th>当前司机与车辆</th><th>时间要求</th><th>操作</th></tr></thead><tbody>${list.map(s => dispatchRow(s)).join('')}</tbody></table></div>` : A.emptyHTML('没有符合条件的运输任务', '请调整筛选条件，或在订单管理中登记新订单。')}</div></div>`;
  };
  A.forms['dispatch-filter'] = async (form, submitter, fd) => A.navigate('dispatch', { q: fd.get('q') || '', status: fd.get('status') || '' });
  A.actions['dispatch-reset'] = () => A.navigate('dispatch');

  function dispatchRow(s) {
    const canAssign = s.status === 'pending_dispatch';
    const canRespond = s.status === 'pending_confirmation' && s.assignment_id;
    const canTrack = ['assigned','loaded','in_transit','arrived','exception'].includes(s.status) && s.assignment_id;
    const canReassign = ['pending_confirmation','assigned','exception'].includes(s.status) && s.assignment_id;
    let ops = '';
    if (canAssign) ops += `<button type="button" class="btn small primary" data-action="open-candidates" data-id="${s.id}" data-kind="assign">推荐并派车</button>`;
    if (canRespond) ops += `<button type="button" class="btn small primary" data-action="open-respond" data-assignment="${s.assignment_id}" data-category="${e(s.driver_category)}" data-driver="${e(s.driver_name)}" data-phone="${e(s.driver_phone || '')}" data-ship="${e(s.shipment_no)}">登记司机答复</button>`;
    if (canTrack) ops += `<button type="button" class="btn small ${canRespond ? '' : 'primary'}" data-action="open-tracking" data-id="${s.id}" data-order="${s.customer_order_id}">物流更新</button>`;
    if (canReassign) ops += `<button type="button" class="btn small" data-action="open-candidates" data-id="${s.id}" data-kind="reassign">改派</button>`;
    ops += `<button type="button" class="btn small" data-action="open-order" data-id="${s.customer_order_id}">详情</button>`;
    return `<tr><td><div class="order-no">${e(s.shipment_no)}</div><div class="table-sub">${e(s.order_no)}${s.seq_no ? ' · 第 ' + s.seq_no + ' 车' : ''}<br>${e(s.factory_name_snapshot)}</div></td><td><div class="table-main">${e(s.origin)} → ${e(s.destination)}</div><div class="table-sub">${e(s.cargo_name)} · ${A.fmtWeight(s.weight_kg)} · ${num(s.volume_m3)} m³<br>≥${num(s.min_length_m)}米 ${s.required_body_type ? A.bodyTypeLabel(s.required_body_type) : '不限厢体'}${s.rain_sensitive ? ' · 怕雨' : ''}${s.shock_sensitive ? ' · 怕震' : ''}${s.precision_sensitive ? ' · 精密' : ''}${s.large_machinery ? ' · 大型机械' : ''}<br><b>本车司机承运费 ${money(s.driver_freight_yuan)}</b></div></td><td>${A.statusBadge(s.status)}${s.eta_at ? `<div class="table-sub">预计到达 ${fmtDT(s.eta_at)}</div>` : ''}${s.last_location_text ? `<div class="table-sub">${e(s.last_location_text)}</div>` : ''}</td><td>${s.assignment_id ? person(s.driver_id, s.driver_name, `${s.driver_phone || ''} · ${s.driver_category === 'internal' ? '内部专职' : '合作司机'}`) + `<div class="table-sub" style="margin-top:4px">${e(s.vehicle_plate)} · ${e(s.body_label)} ${num(s.vehicle_length_m)} 米${s.is_temp_vehicle ? ' · 临时换车' : ''}</div>` : '<span class="muted">尚未派车</span>'}</td><td class="nowrap"><div class="small">装货 ${fmtDT(s.pickup_start_at)} 起</div><div class="small muted">送达要求 ${fmtDT(s.delivery_deadline_at)}</div></td><td><div class="actions">${ops}</div></td></tr>`;
  }

  /* ================= 推荐候选与确认派车 ================= */
  A.actions['open-candidates'] = async el => { await openCandidates(Number(el.dataset.id), el.dataset.kind || 'assign'); };
  async function openCandidates(shipId, kind) {
    const [cd, dd, vd] = await Promise.all([api(`/api/shipments/${shipId}/candidates`), api('/api/drivers'), api('/api/vehicles')]);
    const cs = cd.candidates || [], sh = cd.shipment;
    const attrs = [sh.rain_sensitive && '怕雨', sh.shock_sensitive && '怕震', sh.precision_sensitive && '精密', sh.large_machinery && '大型机械'].filter(Boolean).join('、') || '常规';
    const cards = cs.map((x, i) => `<label class="candidate" style="display:block;cursor:pointer"><div class="candidate-top"><div class="row"><input class="select-radio" type="radio" name="candidate" value="${x.driver_id}:${x.vehicle_id}" ${i === 0 ? 'checked' : ''}><div>${person(x.driver_id, x.driver_name, `${x.driver_category_label} · ${x.driver_phone}`)}</div></div><div class="right"><div class="cand-score">${x.score}<small>分</small></div>${badge(x.level, x.score >= 85 ? 'green' : x.score >= 70 ? 'blue' : 'gray')}</div></div>
      <div class="small" style="font-weight:600">${e(x.plate_no)} ${e(x.vehicle_name || '')} <span class="muted" style="font-weight:400">· ${e(x.vehicle_body_label)} ${num(x.vehicle_length_m)} 米 · ${A.fmtWeight(x.vehicle_load_kg)} · ${x.vehicle_volume_m3 != null ? num(x.vehicle_volume_m3) + ' m³' : '容积未维护'}</span></div>
      <div class="small muted" style="margin-top:4px">常跑区域：${e((x.driver_regions || []).join('、') || '未维护')}${x.region_match ? ' · 匹配目的地' : ''}${x.is_temp ? ' · 非固定绑定车辆' : ' · 固定绑定人车'}</div>
      <div class="cand-reasons">${(x.reasons || []).map(r => `<span class="${/匹配|历史|固定/.test(r) ? 'good' : /需填写/.test(r) ? 'warn' : ''}">${e(r)}</span>`).join('')}</div></label>`).join('');
    const driverOpts = (dd.drivers || []).filter(d => d.manual_status === 'available').map(d => [d.id, `${d.name}（${A.categoryLabel(d.category)} · ${d.derived_status_label || d.derived_status || '可评估'} · ${d.binding ? d.binding.plate_no : '未固定绑定'}）`]);
    const vehicleOpts = (vd.vehicles || []).filter(v => v.manual_status === 'available').map(v => [v.id, `${v.plate_no} · ${A.bodyTypeLabel(v.body_type)} ${num(v.length_m)} 米 · ${A.fmtWeight(v.rated_load_kg)} · ${v.derived_status_label || v.derived_status || '可评估'}`]);
    const html = `<form id="candidate-form" data-form="candidate-confirm"><input type="hidden" name="shipment_id" value="${shipId}"><input type="hidden" name="kind" value="${kind}"><div data-form-error></div>
      <div class="info-box mb-12"><b>${e(sh.shipment_no)} · ${e(sh.cargo_name)}</b> → ${e(sh.destination)}<br>${A.fmtWeight(sh.weight_kg)} · ${num(sh.volume_m3)} m³ · 最小 ${num(sh.min_length_m)} 米 · 要求 ${sh.required_body_type ? A.bodyTypeLabel(sh.required_body_type) : '不限厢体'} · ${e(attrs)}</div>
      <div class="warn-box mb-12">${kind === 'reassign' ? '<b>改派说明：</b>确认后将结束当前司机车辆的占用，历史派车记录完整保留，新方案仍需司机电话确认。' : '<b>确认说明：</b>点击下方按钮后生成派车方案并暂时预留司机与车辆，状态变为「待司机确认」，不会直接视为司机已接受。'}</div>
      <div class="form-grid mb-12"><div class="field"><label>本车约定司机承运费（元）<span class="req">*</span></label><input type="number" name="driver_freight_yuan" min="0" max="99999999" step="0.01" value="${Number(sh.driver_freight_yuan).toFixed(2)}" required><div class="hint">${kind === 'reassign' ? '默认沿用该车当前计划承运费，可按新司机重新约定；历史派车记录的金额不会改写。' : '请与司机确认本车承运费用；该金额计入本车司机成本，本车客户运费不变。'}</div></div><div class="field"><label>本车客户运费（已分配）</label><div class="info-box">${money(sh.customer_freight_yuan)}<div class="table-sub">来自整单合同运费按车分摊，不在派车时修改；本车毛利 = 本车客户运费 − 司机承运费。</div></div></div></div>
      <div class="card-head"><h3>合规候选 · 按推荐分排序</h3><small>共 ${cs.length} 组通过硬性校验</small></div>
      ${cs.length ? `<div class="candidate-grid">${cards}</div>` : `<div class="warn-box mb-12">当前没有同时满足车型、可用状态与时段不冲突的可用人车组合。请检查车辆/司机档案、维修状态，或先处理现有任务占用；也可等待合适资源释放后重试。</div>`}
      <details class="mt-12" ${cs.length ? '' : 'open'}><summary style="cursor:pointer;font-size:13px;font-weight:600">人工调整：从全公司可用资源中另行选择</summary><div class="info-box mt-8">区域匹配、历史合作、固定绑定仅为推荐因素。人工可选择任一当前可用司机和车辆；提交时仍由服务器强制校验车型参数、证件/停用状态、司机车辆占用与时间冲突，不匹配会明确拒绝并说明原因。${kind === 'reassign' ? ' 人工选择也需填写改派原因。' : ''}</div>
        <div class="form-grid mt-12"><div class="field"><label>司机（人工指定）</label><select name="driver_id">${A.options(driverOpts, '', '不人工指定，使用上方选中的推荐候选')}</select></div><div class="field"><label>车辆（人工指定）</label><select name="vehicle_id">${A.options(vehicleOpts, '', '不人工指定，使用上方选中的推荐候选')}</select></div>
        ${kind === 'reassign' ? '<div class="field span-2"><label>改派原因<span class="req">*</span></label><textarea name="reassign_reason" rows="2" maxlength="300" placeholder="请写明改派原因，如司机临时无法承运、车辆故障、路线调整等" required></textarea></div>' : ''}
        <div class="field span-2"><label>临时换车 / 临时调配原因${kind === 'assign' ? '（非固定绑定车辆时必填）' : '（非固定绑定车辆时必填，未填时沿用改派原因）'}</label><input name="temp_change_reason" maxlength="300" placeholder="固定绑定人车正常派车可留空；临时换车必须说明原因并留痕"></div></div></details></form>`;
    A.openModal({ title: kind === 'reassign' ? '选择改派方案并确认' : '智能筛选推荐 · 确认派车', subtitle: cd.note || '常跑区域和历史合作仅作为推荐加分，不限制人工调整。', size: 'xl', html, footer: `<span class="left-note">前端不自动派单，需由你点击确认</span><button type="button" class="btn" data-action="modal-close">取消</button><button type="submit" form="candidate-form" class="btn primary" ${cs.length ? '' : ''}>${kind === 'reassign' ? '确认改派，待司机确认' : '确认派车方案，待司机确认'}</button>` });
  }
  A.forms['candidate-confirm'] = async (form, submitter, fd) => {
    let driverId = fd.get('driver_id'), vehicleId = fd.get('vehicle_id');
    if (!!driverId !== !!vehicleId) throw new Error('人工调整时请同时选择司机与车辆；否则请清空人工选择并使用推荐候选。');
    if (!driverId) { const pick = fd.get('candidate'); if (!pick) throw new Error('请选择一组推荐候选，或在人工调整中指定司机与车辆。'); [driverId, vehicleId] = pick.split(':'); }
    const body = { driver_id: Number(driverId), vehicle_id: Number(vehicleId), temp_change_reason: fd.get('temp_change_reason') || '' };
    const driverFreight = Number(fd.get('driver_freight_yuan'));
    if (fd.get('driver_freight_yuan') === '' || !Number.isFinite(driverFreight) || driverFreight < 0) throw new Error('请填写本车合法的非负司机承运费（最多两位小数）。');
    body.driver_freight_yuan = driverFreight;
    const kind = fd.get('kind'), id = fd.get('shipment_id');
    if (kind === 'reassign') { body.reason = fd.get('reassign_reason') || ''; if (!body.reason) throw new Error('改派必须填写原因。'); }
    await api(`/api/shipments/${id}/${kind === 'reassign' ? 'reassign' : 'assign'}`, { method: 'POST', body });
    A.closeModal(); A.toast(kind === 'reassign' ? '已提交改派方案，请电话联系新司机并登记答复。' : '已确认派车方案，请尽快电话联系司机并登记答复。', 'success', 4500); A.render();
  };

  /* ================= 登记司机电话答复 ================= */
  A.actions['open-respond'] = el => {
    const internal = el.dataset.category === 'internal', aid = el.dataset.assignment;
    const options = internal ? [['accepted', '接受任务，确认履约'], ['unable', '确实无法接单（须填写原因，退回待调度）']] : [['accepted', '接受任务'], ['refused', '拒绝任务（须填写原因，退回待调度）']];
    const html = `<form id="respond-form" data-form="respond-save"><input type="hidden" name="assignment_id" value="${aid}"><div data-form-error></div>
      <div class="info-box mb-12"><b>${e(el.dataset.driver)}</b>${el.dataset.phone ? ' · 电话 ' + e(el.dataset.phone) : ''} · 运输单 ${e(el.dataset.ship)}<br>${internal ? '内部专职司机接到调度任务后，正常情况必须履行；如确有时间冲突或客观原因不能接单，请选择「无法接单」并如实记录原因，由调度员重新安排。' : '合作司机可自主决定接受或拒绝；拒绝必须记录原因。'}</div>
      <div class="field mb-12"><label>电话确认结果<span class="req">*</span></label>${options.map((o, i) => `<label class="check"><input type="radio" name="response" value="${o[0]}" ${i === 0 ? 'checked' : ''}> ${e(o[1])}</label>`).join('')}</div>
      <div class="field mb-12"><label>原因 / 沟通备注</label><textarea name="reason" rows="3" maxlength="300" placeholder="拒绝或无法接单时必须填写具体原因；接受时可填写确认备注"></textarea></div>
      <div class="info-box">系统记录的是调度员代录的司机电话答复，日志会保留操作账号、登记时间及司机答复原因，不会伪造司机自行登录操作。</div></form>`;
    A.openModal({ title: '登记司机电话答复', subtitle: '请先通过电话联系司机确认，再如实登记结果', size: 'md', html, footer: `<button type="button" class="btn" data-action="modal-close">取消</button><button type="submit" form="respond-form" class="btn primary">保存答复</button>` });
  };
  A.forms['respond-save'] = async (form, submitter, fd) => {
    const res = fd.get('response'), reason = (fd.get('reason') || '').trim();
    if (res !== 'accepted' && !reason) throw new Error('拒绝或无法接单必须填写原因，以便留痕并重新调度。');
    await api(`/api/assignments/${fd.get('assignment_id')}/respond`, { method: 'POST', body: { response: res, reason } });
    A.closeModal(); A.toast(res === 'accepted' ? '已登记司机接受，任务进入「已派车」。' : '已登记司机反馈及原因，资源占用已释放，任务退回待调度。', 'success', 4500); A.render();
  };

  /* ================= 物流跟踪 ================= */
  A.actions['open-tracking'] = async el => {
    const oid = el.dataset.order || el.dataset.orderId; if (!oid) { A.toast('缺少订单信息。', 'error'); return; }
    const od = await api('/api/orders/' + oid); const s = (od.order.shipments || []).find(x => x.id === Number(el.dataset.id)); if (!s) { A.toast('未找到运输任务。', 'error'); return; }
    const a = s.active_assignment; if (!a) { A.toast('该任务没有有效的已接受派车记录，不能录入物流。', 'error'); return; }
    const statuses = ['assigned','loaded','in_transit','arrived','completed','exception']; const rank = { assigned: 0, loaded: 1, in_transit: 2, arrived: 3, completed: 4 };
    const floor = s.resume_from || s.status;
    let next = s.status === 'exception' ? (rank[floor] > 2 ? floor : 'in_transit') : (s.status === 'arrived' ? 'completed' : statuses[Math.min(4, rank[s.status] + 1)]);
    const eta = A.toInput(s.eta_at || new Date(Date.now() + 4 * 3600e3));
    const opts = statuses.map(st => { const blocked = st !== 'exception' && rank[st] < rank[floor]; return `<option value="${st}" ${st === next ? 'selected' : ''} ${blocked ? 'disabled' : ''}>${e(A.statusLabel(st))}${blocked ? '（不可回退）' : ''}</option>`; }).join('');
    const html = `<form id="tracking-form" data-form="tracking-save"><input type="hidden" name="shipment_id" value="${s.id}"><div data-form-error></div>
      <div class="warn-box mb-12"><b>请先电话联系司机：${e(a.driver_name_snapshot)}</b>${a.driver_phone ? '' : ''} · 车辆 ${e(a.vehicle_plate_snapshot)} · 当前状态：${e(A.statusLabel(s.status))}<br>本系统不做 GPS 自动定位，以下信息由调度员人工跟进后录入。每次提交都会新增一条记录，旧轨迹不会被覆盖。</div>
      <div class="form-grid"><div class="field"><label>最新运输状态<span class="req">*</span></label><select name="status" required>${opts}</select><div class="hint">常规状态只能向前推进；发生异常时请选择「运输异常」，恢复时再录入实际状态。</div></div>
        <div class="field"><label>预计到达时间<span class="req">*</span></label><input type="datetime-local" name="eta_at" value="${eta}" required><div class="hint">请填写明确的日期时间；例如电话里说“明天下午”，请换算为预计时间。完成时可留默认值，系统按完成时刻记录。</div></div>
        <div class="field span-2"><label>当前位置 / 位置描述<span class="req">*</span></label><input name="location_text" maxlength="200" placeholder="例如：已到河北境内；或 南京市江宁区某物流园" required></div>
        <div class="field"><label>所在省份</label><input name="location_province" maxlength="40" placeholder="例如：河北省"></div><div class="field"><label>所在城市</label><input name="location_city" maxlength="40" placeholder="例如：廊坊市"></div>
        <div class="field span-2"><label>物流备注</label><textarea name="note" rows="2" maxlength="1000" placeholder="例如：路况正常；京港澳高速排队约 2 小时；车辆故障等待救援"></textarea></div></div>
      <div class="info-box mt-12">预计到达时间将用于超时监督；每次更新后，“长时间未更新”的计时从本次更新时间重新计算。</div></form>`;
    A.openModal({ title: '新增物流跟踪记录', subtitle: `${s.shipment_no} · ${s.cargo_name}`, size: 'lg', html, footer: `<button type="button" class="btn" data-action="modal-close">取消</button><button type="submit" form="tracking-form" class="btn primary">保存本次物流更新</button>` });
  };
  A.forms['tracking-save'] = async (form, submitter, fd) => {
    const status = fd.get('status'), eta = fd.get('eta_at');
    if (status !== 'completed' && !eta) throw new Error('请填写预计到达时间，便于调度与超时监督。');
    await api(`/api/shipments/${fd.get('shipment_id')}/tracking`, { method: 'POST', body: { status, location_text: fd.get('location_text'), location_province: fd.get('location_province') || '', location_city: fd.get('location_city') || '', eta_at: eta || null, note: fd.get('note') || '' } });
    A.closeModal(); A.toast(status === 'completed' ? '已签收完成，司机与车辆占用已释放。' : '物流更新已保存，完整时间线已追加。', 'success'); A.render();
  };

  /* ================= 取消 ================= */
  A.actions['order-cancel'] = el => openCancel('order', el.dataset.id, '取消订单', '将取消该客户订单下所有未完成的运输任务并释放有效司机车辆占用，已完成/已取消的历史不会被删除。');
  A.actions['shipment-cancel'] = el => openCancel('shipment', el.dataset.id, `取消运输任务 ${el.dataset.no || ''}`, '将取消该车运输任务并释放有效司机车辆占用。此操作写入日志与时间线，不能恢复为原记录。');
  function openCancel(kind, id, title, note) {
    const html = `<form id="cancel-form" data-form="cancel-save"><input type="hidden" name="kind" value="${kind}"><input type="hidden" name="id" value="${id}"><div data-form-error></div><div class="warn-box mb-12">${e(note)}</div><div class="field"><label>取消原因<span class="req">*</span></label><textarea name="reason" rows="3" maxlength="300" required placeholder="请填写客户取消、计划变更等具体原因"></textarea></div></form>`;
    A.openModal({ title, size: 'md', html, footer: `<button type="button" class="btn" data-action="modal-close">暂不取消</button><button type="submit" form="cancel-form" class="btn danger solid">确认取消</button>` });
  }
  A.forms['cancel-save'] = async (form, submitter, fd) => {
    const kind = fd.get('kind'), id = fd.get('id'); await api(`/api/${kind === 'order' ? 'orders' : 'shipments'}/${id}/cancel`, { method: 'POST', body: { reason: fd.get('reason') } });
    A.closeModal(); A.toast('已取消，原因已记录。', 'success'); if (A.route.name === 'order-detail') A.render(); else A.navigate('orders');
  };

  /* ================= 拆单 ================= */
  function splitRow(leg, i) {
    const l = leg || {};
    return `<div class="split-row" data-split-row><div class="split-row-head"><span>第 <span data-split-num>${i + 1}</span> 车 · 独立调度与跟踪</span><button type="button" class="btn-icon" data-action="split-remove" title="移除此车">×</button></div>
      <div class="form-grid"><div class="field"><label>货物名称<span class="req">*</span></label><input data-k="cargo_name" maxlength="80" value="${e(l.cargo_name || '')}" required></div><div class="field"><label>货物说明</label><input data-k="cargo_description" maxlength="500" value="${e(l.cargo_description || '')}"></div>
      <div class="field"><label>重量（千克）<span class="req">*</span></label><input data-k="weight_kg" type="number" min="0.1" step="0.1" value="${l.weight_kg || ''}" required></div><div class="field"><label>体积（立方米）<span class="req">*</span></label><input data-k="volume_m3" type="number" min="0.01" step="0.01" value="${l.volume_m3 || ''}" required></div>
      <div class="field"><label>本车向工厂收取的运费（元）<span class="req">*</span></label><input data-k="customer_freight_yuan" type="number" min="0" max="99999999" step="0.01" value="${l.customer_freight_yuan != null ? Number(l.customer_freight_yuan).toFixed(2) : ''}" placeholder="按车分配合同运费" required></div><div class="field"><label>本车司机承运费（元）<span class="req">*</span></label><input data-k="driver_freight_yuan" type="number" min="0" max="99999999" step="0.01" value="${l.driver_freight_yuan != null ? Number(l.driver_freight_yuan).toFixed(2) : ''}" placeholder="每车独立约定" required></div>
      <div class="field span-2"><label>本车费用口径</label><div class="hint">本车毛利 = 本车客户运费 − 本车司机承运费。各车客户运费之和必须等于整单合同运费；司机承运费可在派车或改派时调整，按当前有效任务计入。</div></div>
      <div class="field"><label>最小车长（米）</label><input data-k="min_length_m" type="number" min="0" step="0.1" value="${l.min_length_m != null ? l.min_length_m : 4.2}"></div><div class="field"><label>要求厢体</label><select data-k="required_body_type"><option value="">不限</option>${['box','high_fence','flatbed','stake'].map(b => A.option(b, A.bodyTypeLabel(b), l.required_body_type || '')).join('')}</select></div>
      <div class="span-2 checks-inline"><label class="check"><input type="checkbox" data-k="rain_sensitive" ${l.rain_sensitive ? 'checked' : ''}> 怕雨</label><label class="check"><input type="checkbox" data-k="shock_sensitive" ${l.shock_sensitive ? 'checked' : ''}> 怕震</label><label class="check"><input type="checkbox" data-k="precision_sensitive" ${l.precision_sensitive ? 'checked' : ''}> 精密</label><label class="check"><input type="checkbox" data-k="large_machinery" ${l.large_machinery ? 'checked' : ''}> 大型机械</label></div>
      <div class="field span-2"><label>货物备注</label><input data-k="notes" maxlength="500" value="${e(l.notes || '')}"></div></div></div>`;
  }
  A.actions['order-split'] = async el => {
    const od = await api('/api/orders/' + el.dataset.id); const o = od.order; const s = o.shipments[0];
    const html = `<form id="split-form" data-form="order-split-save"><input type="hidden" name="order_id" value="${o.id}"><div data-form-error></div>
      <input type="hidden" name="expected_customer_freight_cents" value="${Math.round(Number(o.customer_freight_cents))}">
      <div class="info-box mb-12">原订单 <b>${e(o.order_no)}</b> 将拆成多车，运输单号自动为 <span class="mono">${e(o.order_no)}-1、${e(o.order_no)}-2…</span>。对外仍是一张客户订单，只计一次客户订单量，不会重复统计。整单客户合同运费为 <b>${money(o.customer_freight_yuan)}</b>，请按车分配，各车合计必须等于该金额。路线、装货窗口和客户送达要求沿用原订单；每车分别填写货物、客户运费及司机承运费，独立派车、跟踪、改派、取消。</div>
      <input type="hidden" name="revision" value="${o.revision}">
      <div class="field"><label>原单 ${s.weight_kg} kg / ${s.volume_m3} m³ · 总量变化时请填写重新核量原因</label><input name="quantity_reason" maxlength="300"></div>
      <div id="split-rows">${splitRow(s, 0)}${splitRow(null, 1)}</div>
      <button type="button" class="btn" data-action="split-add">＋ 再增加一车</button>
      <div class="warn-box mt-12">只有尚未派过车且为待调度的单车订单可拆；拆分提交后不可合并回原单车记录。</div></form>`;
    A.openModal({ title: `拆分订单 ${o.order_no}`, subtitle: '适用于一次运输需求一辆车拉不完、需要多辆车承运的情况', size: 'xl', html, footer: `<span class="left-note">至少两车，最多 30 车</span><button type="button" class="btn" data-action="modal-close">取消</button><button type="submit" form="split-form" class="btn primary">确认拆分为多车</button>` });
  };
  A.actions['split-add'] = () => { const box = A.$('#split-rows'); if (!box) return; if (box.querySelectorAll('[data-split-row]').length >= 30) { A.toast('最多拆分为 30 个运输任务。', 'warning'); return; } box.insertAdjacentHTML('beforeend', splitRow(null, box.querySelectorAll('[data-split-row]').length)); };
  A.actions['split-remove'] = el => { const box = A.$('#split-rows'); if (!box) return; if (box.querySelectorAll('[data-split-row]').length <= 2) { A.toast('拆单至少需要保留两车。', 'warning'); return; } el.closest('[data-split-row]').remove(); box.querySelectorAll('[data-split-row]').forEach((r, i) => { const n = r.querySelector('[data-split-num]'); if (n) n.textContent = i + 1; }); };
  A.forms['order-split-save'] = async (form, submitter, fd) => {
    const rows = Array.from(form.querySelectorAll('[data-split-row]')); if (rows.length < 2) throw new Error('拆单至少需要两车。');
    if (rows.some(r => r.querySelector('[data-k="customer_freight_yuan"]').value === '')) throw new Error('请为每一车填写向工厂收取的客户运费（可为 0）。');
    if (rows.some(r => r.querySelector('[data-k="driver_freight_yuan"]').value === '')) throw new Error('请为每一车填写司机承运费（可为 0）。');
    const legs = rows.map((r, i) => { const g = k => { const x = r.querySelector(`[data-k="${k}"]`); return x ? x.value : ''; }; const ck = k => { const x = r.querySelector(`[data-k="${k}"]`); return !!(x && x.checked); }; return { cargo_name: g('cargo_name').trim(), cargo_description: g('cargo_description'), weight_kg: Number(g('weight_kg')), volume_m3: Number(g('volume_m3')), min_length_m: Number(g('min_length_m') || 0), required_body_type: g('required_body_type') || null, rain_sensitive: ck('rain_sensitive'), shock_sensitive: ck('shock_sensitive'), precision_sensitive: ck('precision_sensitive'), large_machinery: ck('large_machinery'), notes: g('notes'), customer_freight_yuan: Number(g('customer_freight_yuan')), driver_freight_yuan: Number(g('driver_freight_yuan')) }; });
    const allocatedCents = legs.reduce((sum, leg) => sum + Math.round(Number(leg.customer_freight_yuan) * 100), 0);
    const expectedCents = Number(fd.get('expected_customer_freight_cents'));
    if (allocatedCents !== expectedCents) throw new Error(`各车客户运费合计 ¥${(allocatedCents / 100).toFixed(2)} 必须等于订单合同运费 ¥${(expectedCents / 100).toFixed(2)}；请调整各车金额后再提交。`);
    const res = await api(`/api/orders/${fd.get('order_id')}/split`, { method: 'POST', body: { legs, revision: fd.get('revision'), quantity_reason: fd.get('quantity_reason') } }); A.closeModal(); A.toast(`已拆分为 ${legs.length} 车，运输单号已按 -1、-2… 生成。`, 'success', 4500); A.navigate('order-detail', { id: res.order.id });
  };

  /* ================= 物流跟踪与监督 ================= */
  A.views.tracking = async function (params, c, seq) {
    c.innerHTML = `<div class="page">${A.loadingHTML(5)}</div>`;
    const tab = params.tab === 'progress' ? 'progress' : 'alerts';
    if (tab === 'alerts') {
      const d = await api('/api/alerts'); if (seq !== A.state.renderSeq) return; A.state.alerts = d.alerts || []; const s = d.settings;
      c.innerHTML = `<div class="page">${pageHead('物流跟踪与异常监督', `按主机当前时间实时计算 · 生成于 ${fmtDT(d.generated_at)}。阈值由总经理在系统设置中维护。`, A.isManager() ? '<button type="button" class="btn" data-action="nav" data-nav="settings">调整监督阈值</button><button type="button" class="btn" data-action="nav" data-nav="reports">运营报表</button>' : '')}
        <div class="tabs"><button type="button" class="tab active" data-action="tracking-tab" data-tab="alerts">异常与超时提醒 <span class="count">${d.alerts.length}</span></button><button type="button" class="tab" data-action="tracking-tab" data-tab="progress">在途跟踪与物流更新</button></div>
        <div class="grid-3 mb-16"><div class="card"><div class="stat-line"><span class="label">物流未更新阈值</span><b>${s.stale_hours} 小时</b></div><div class="stat-line"><span class="label">待调度超时阈值</span><b>${s.pending_hours} 小时</b></div><div class="stat-line"><span class="label">待司机确认跟进阈值</span><b>${s.confirm_hours} 小时</b></div></div><div class="card"><div class="stat-line"><span class="label">物流长时间未更新</span><b style="color:#b45309">${d.alerts.filter(a => a.types.includes('stale')).length} 单</b></div><div class="stat-line"><span class="label">超过预计到达仍未到达</span><b style="color:#b91c1c">${d.alerts.filter(a => a.types.includes('overdue_eta')).length} 单</b></div><div class="stat-line"><span class="label">超过客户要求送达时间</span><b style="color:#b91c1c">${d.alerts.filter(a => a.types.includes('deadline_missed')).length} 单</b></div></div><div class="card"><div class="stat-line"><span class="label">运输异常任务</span><b style="color:#b91c1c">${d.alerts.filter(a => a.types.includes('exception')).length} 单</b></div><div class="stat-line"><span class="label">待调度超时未处理</span><b>${d.alerts.filter(a => a.types.includes('unhandled')).length} 单</b></div><div class="stat-line"><span class="label">待司机确认超时</span><b>${d.alerts.filter(a => a.types.includes('pending_confirm')).length} 单</b></div></div></div>
        <div class="card">${d.alerts.length ? `<div class="alert-list">${d.alerts.map(a => alertItem(a)).join('')}</div>` : A.emptyHTML('暂无异常或超时提醒', '所有进行中任务均在监督时限内。可切换到「在途跟踪」查看并录入最新物流。', '✓')}</div></div>`;
    } else {
      const [sd, ad] = await Promise.all([api('/api/shipments?status=open&page=' + encodeURIComponent(params.page || 1)), api('/api/alerts')]); if (seq !== A.state.renderSeq) return;
      const all = (sd.shipments || []).filter(s => !['completed','cancelled','superseded'].includes(s.status)); const alertMap = Object.fromEntries((ad.alerts || []).map(a => [a.shipment_id, a]));
      c.innerHTML = `<div class="page">${pageHead('在途跟踪与物流更新', '所有尚未结束的运输任务。点击「物流更新」记录你电话联系司机后的最新位置、状态、预计到达时间和备注；历史轨迹保留在订单详情。', '')}
        <div class="tabs"><button type="button" class="tab" data-action="tracking-tab" data-tab="alerts">异常与超时提醒 <span class="count">${ad.alerts.length}</span></button><button type="button" class="tab active" data-action="tracking-tab" data-tab="progress">在途跟踪与物流更新</button></div>
        <div class="module-banner"><span><b>信息由调度员人工录入</b> · 本版不接 GPS、地图、短信或微信自动通知。司机端不开放，电话确认结果由调度员代录。</span></div>
        ${A.pager(sd)}<div class="card">${all.length ? `<div class="table-wrap"><table class="table"><thead><tr><th>运输任务 / 工厂</th><th>路线与货物</th><th>状态</th><th>司机 / 车辆</th><th>最新位置与跟踪</th><th>预计到达</th><th>操作</th></tr></thead><tbody>${all.map(s => { const al = alertMap[s.id]; const canTrack = s.assignment_id && ['assigned','loaded','in_transit','arrived','exception'].includes(s.status); return `<tr><td><div class="order-no">${e(s.shipment_no)}</div><div class="table-sub">${e(s.factory_name_snapshot)}</div></td><td><div class="table-main">${e(s.origin)} → ${e(s.destination)}</div><div class="table-sub">${e(s.cargo_name)} · ${A.fmtWeight(s.weight_kg)}</div></td><td>${A.statusBadge(s.status)}${al ? `<div class="mt-8">${badge(al.severity === 'critical' ? '紧急提醒' : '待跟进', al.severity === 'critical' ? 'red' : 'amber')}</div>` : ''}</td><td>${s.assignment_id ? person(s.driver_id, s.driver_name, `${s.driver_phone || ''} · ${e(s.vehicle_plate)}`) : '<span class="muted">尚未派车</span>'}</td><td style="max-width:270px"><div>${e(s.last_location_text || '暂无跟踪记录')}</div><div class="table-sub">${s.last_tracking_at ? '最后更新 ' + fmtDT(s.last_tracking_at) + ' · ' + A.ago(s.last_tracking_at) : '尚未开始物流跟踪'}${al ? `<br><span style="color:${al.severity === 'critical' ? '#b91c1c' : '#b45309'}">${e(al.summary)}</span>` : ''}</div></td><td class="nowrap">${s.eta_at ? fmtDT(s.eta_at) : '—'}</td><td><div class="actions">${canTrack ? `<button type="button" class="btn small primary" data-action="open-tracking" data-id="${s.id}" data-order="${s.customer_order_id}">物流更新</button>` : ''}${s.status === 'pending_confirmation' ? `<button type="button" class="btn small primary" data-action="open-respond" data-assignment="${s.assignment_id}" data-category="${e(s.driver_category)}" data-driver="${e(s.driver_name)}" data-phone="${e(s.driver_phone || '')}" data-ship="${e(s.shipment_no)}">登记答复</button>` : ''}${s.status === 'pending_dispatch' ? `<button type="button" class="btn small primary" data-action="navigate-dispatch">去调度</button>` : ''}<button type="button" class="btn small" data-action="open-order" data-id="${s.customer_order_id}">时间线</button></div></td></tr>`; }).join('')}</tbody></table></div>` : A.emptyHTML('当前没有进行中的运输任务', '可切换到「异常与超时提醒」查看监督结果。')}</div></div>`;
    }
  };
  A.actions['tracking-tab'] = el => A.navigate('tracking', { tab: el.dataset.tab });
  A.actions['navigate-dispatch'] = () => A.navigate('dispatch');

  /* ================= 报表 ================= */
  A.views.reports = async function (params, c, seq) {
    c.innerHTML = `<div class="page">${A.loadingHTML(6)}</div>`;
    const range = params.range || 'today'; const qs = new URLSearchParams({ range }); if (range === 'custom') { qs.set('start', params.start || A.startOfDayISO(-6)); qs.set('end', params.end || A.startOfDayISO(0)); }
    const d = await api('/api/reports?' + qs); if (seq !== A.state.renderSeq) return; A.state.report = d;
    const sc = d.status_counts || {}; const maxOrders = Math.max(1, ...d.factories.map(f => f.orders_count), ...d.dispatchers.map(x => x.orders_created), ...d.drivers.map(x => x.assignments));
      c.innerHTML = `<div class="page">${pageHead('报表与统计', `${d.period.label} · 按下单时间归属、按有效运输任务汇总${range === 'custom' ? '（自定义可跨周期）' : ''}。含客户运费、司机承运成本与毛利经营测算；不做财务结算、发票或市场部对接。`, '<button type="button" class="btn" data-action="report-export">导出当前报表 CSV</button>')}
      <div class="toolbar"><div class="segmented">${[['today','当日'],['week','本周'],['month','本月'],['custom','自定义']].map(r => `<button type="button" class="${range === r[0] ? 'active' : ''}" data-action="report-range" data-range="${r[0]}">${r[1]}</button>`).join('')}</div>
        ${range === 'custom' ? `<form class="row" data-form="report-custom" id="report-custom"><input type="date" name="start" value="${e(qs.get('start'))}" required><span class="muted">至</span><input type="date" name="end" value="${e(qs.get('end'))}" required><button type="submit" class="btn primary">查询</button></form>` : `<span class="small muted">统计区间：${fmtDT(d.period.start_at)} 至 ${fmtDT(d.period.end_at)}</span>`}</div>
      <div class="kpi-grid">${kpi('客户订单量', num(d.customer_orders_count), '拆分多车仍只计一张客户订单', '▤', 'blue')}${kpi('运输任务量', num(d.shipments_count), '按实际运输车次统计', '➜', 'teal')}${kpi('已完成车次', num(d.completed_in_period), '按完成时间统计', '✓', 'green')}${kpi('异常车次', num(sc.exception || 0), `待调度 ${num(sc.pending_dispatch || 0)} · 在途 ${num((sc.assigned || 0) + (sc.loaded || 0) + (sc.in_transit || 0) + (sc.arrived || 0))}`, '!', 'red')}</div>
      <div class="kpi-grid mt-16">${kpi('有效任务客户运费', money(Number(d.customer_freight_cents || 0) / 100), '按有效运输任务分摊的合同运费合计', '¥', 'blue')}${kpi('司机承运成本', money(Number(d.driver_freight_cents || 0) / 100), '当前有效任务的约定司机成本合计', '¥', 'amber')}${kpi('经营毛利', `<span style="color:${Number(d.gross_profit_cents) < 0 ? '#b91c1c' : '#047857'}">${money(Number(d.gross_profit_cents || 0) / 100)}</span>`, '有效任务客户运费 − 司机承运成本', '¥', Number(d.gross_profit_cents) < 0 ? 'red' : 'green')}${kpi('毛利率', d.gross_margin_pct == null ? '—' : num(d.gross_margin_pct) + '%', '毛利 ÷ 有效任务客户运费', '％', 'teal')}</div>
      <div class="info-box mt-12"><b>经营测算口径：</b>仅归集统计区间内登记的客户订单。客户运费按各运输任务已分摊的合同金额合计，司机成本按约定承运费合计，二者都只计未取消、未替换的有效任务（包含待确认、执行中、已完成及异常任务）。拆单时各车客户运费合计等于整单合同运费；某一车取消后，仅剔除该车对应的收入与成本。该口径用于经营分析，不等同于已开票、已收款、已付款或会计结算。</div>
      <div class="card"><div class="card-head"><h3>运输任务状态分布</h3><small>统计区间内登记的客户订单所含有效运输任务</small></div><div class="grid-4">${['pending_dispatch','pending_confirmation','assigned','loaded','in_transit','arrived','completed','exception','cancelled'].map(st => `<div class="stat-line"><span class="label">${A.statusBadge(st)}</span><span class="value">${num(sc[st] || 0)} 车</span></div>`).join('')}</div></div>
      <div class="card mt-16"><div class="card-head"><h3>调度员工作量</h3><small>仅显示你可查看范围内的数据</small></div><div class="table-wrap"><table class="table"><thead><tr><th>人员</th><th>当前负责工厂</th><th>登记客户订单</th><th>提交派车方案（含改派）</th><th>录入物流更新</th><th>跟进完成车次</th></tr></thead><tbody>${d.dispatchers.map(x => `<tr><td>${person(x.user_id, x.display_name, x.role_label)}</td><td>${x.factories} 家</td><td><b>${x.orders_created}</b></td><td>${x.assignments_proposed}</td><td>${x.tracking_updates}</td><td>${x.completed_handled}</td></tr>`).join('')}</tbody></table></div></div>
      <div class="grid-2 mt-16"><div class="card"><div class="card-head"><h3>工厂订单统计</h3><small>客户订单量与运输车次分别统计</small></div>${d.factories.length ? `<div class="table-wrap"><table class="table"><thead><tr><th>工厂</th><th>客户订单</th><th>运输车次</th><th>完成</th><th>异常</th><th>待调度</th></tr></thead><tbody>${d.factories.map(f => `<tr><td><div class="table-main">${e(f.name)}</div><div class="table-sub">${e(f.code)}</div></td><td><b>${f.orders_count}</b><div class="progress mt-8" style="width:80px"><span style="width:${Math.max(3, f.orders_count / maxOrders * 100)}%"></span></div></td><td>${f.shipments_count}</td><td>${f.by_status.completed || 0}</td><td>${f.by_status.exception || 0}</td><td>${f.by_status.pending_dispatch || 0}</td></tr>`).join('')}</tbody></table></div>` : A.emptyHTML('暂无工厂数据')}</div>
        <div class="card"><div class="card-head"><h3>司机运输任务统计</h3><small>仅统计有效运输任务与操作记录</small></div>${d.drivers.length ? `<div class="table-wrap"><table class="table"><thead><tr><th>司机</th><th>类别</th><th>收到派车方案</th><th>接受</th><th>拒绝/无法接单</th><th>当前执行中</th><th>期间完成</th></tr></thead><tbody>${d.drivers.map(x => `<tr><td><div class="table-main">${e(x.name)}</div></td><td>${badge(x.category_label, x.category === 'internal' ? 'blue' : 'violet')}</td><td>${x.assignments}</td><td>${x.accepted}</td><td>${(x.refused || 0) + (x.unable || 0)}</td><td>${x.active_now || 0}</td><td>${x.completed_in_period || 0}</td></tr>`).join('')}</tbody></table></div>` : A.emptyHTML('暂无司机数据')}</div></div>
      <div class="small muted mt-12">报表生成时间：${fmtFull(d.generated_at)}。范围：${A.isManager() ? '公司全部工厂与有效账号' : '仅本人名下工厂的订单及由本人录入的相关操作'}。</div>
    </div>`;
  };
  A.actions['report-range'] = el => { if (el.dataset.range === 'custom') A.navigate('reports', { range: 'custom', start: A.startOfDayISO(-6), end: A.startOfDayISO(0) }); else A.navigate('reports', { range: el.dataset.range }); };
  A.forms['report-custom'] = async (form, submitter, fd) => { if (!fd.get('start') || !fd.get('end')) throw new Error('请选择起止日期。'); if (fd.get('start') > fd.get('end')) throw new Error('开始日期不能晚于结束日期。'); A.navigate('reports', { range: 'custom', start: fd.get('start'), end: fd.get('end') }); };
  A.actions['report-export'] = () => {
    const d = A.state.report; if (!d) { A.toast('暂无报表可导出', 'warning'); return; }
    const yuan = cents => (Number(cents || 0) / 100).toFixed(2);
    const q = v => `"${String(v == null ? '' : v).replace(/"/g, '""')}"`; const lines = [[`路衡物流调度报表（${d.period.label}）`], ['指标','数值'], ['客户订单量', d.customer_orders_count], ['运输任务量', d.shipments_count], ['已完成车次', d.completed_in_period], ['有效任务客户运费合计（元）', yuan(d.customer_freight_cents)], ['司机承运成本合计（元）', yuan(d.driver_freight_cents)], ['经营毛利（元）', yuan(d.gross_profit_cents)], ['毛利率（%）', d.gross_margin_pct == null ? '' : d.gross_margin_pct], [], ['调度员','角色','负责工厂数','登记客户订单','提交派车方案','录入物流更新','跟进完成车次'], ...d.dispatchers.map(x => [x.display_name,x.role_label,x.factories,x.orders_created,x.assignments_proposed,x.tracking_updates,x.completed_handled]), [], ['工厂','代码','客户订单','运输车次','完成','异常','待调度'], ...d.factories.map(f => [f.name,f.code,f.orders_count,f.shipments_count,f.by_status.completed || 0,f.by_status.exception || 0,f.by_status.pending_dispatch || 0]), [], ['司机','类别','收到派车方案','接受','拒绝','无法接单','当前执行中','期间完成车次'], ...d.drivers.map(x => [x.name,x.category_label,x.assignments,x.accepted,x.refused || 0,x.unable || 0,x.active_now || 0,x.completed_in_period || 0])];
    const csv = '\ufeff' + lines.map(l => l.map(q).join(',')).join('\r\n'); const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' }); const url = URL.createObjectURL(blob); const a = document.createElement('a'); a.href = url; a.download = `路衡物流报表_${A.startOfDayISO(0)}.csv`; document.body.appendChild(a); a.click(); a.remove(); URL.revokeObjectURL(url); A.toast('已导出 UTF-8 CSV 报表。', 'success');
  };
})();
