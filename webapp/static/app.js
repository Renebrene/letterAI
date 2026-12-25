'use strict';

const state = {
  view: 'emails',
  selectedId: null,
  detail: null,
  models: {
    email: 'qwen3.5:9b',
    thread: 'qwen3.5:9b',
    thread_deep: 'deepseek-r1:14b',
  },
  filters: {
    q: '', client: '', manager: '', category: '', folder: '',
    date_from: '', date_to: '', has_attachments: false, has_links: false,
    is_sent: false, signal_type: '', from_email: '',
  },
  emails: { items: [], total: 0, loading: false, done: false, requestId: 0 },
  reminders: { loaded: false, days: 30, q: '', data: null },
  threads: { items: [], total: 0, loading: false, done: false, q: '', requestId: 0 },
  digest: {
    mode: 'day',
    q: '',
    meta: { date_min: '', date_max: '', total_days: 0 },
    day: { date: '', data: null, loading: false, requestId: 0 },
    brands: { items: [], loaded: false, loading: false, date_min: '', date_max: '' },
    brand: { name: '', from: '', to: '', preset: 'all', data: null, loading: false, limit: 30, requestId: 0, pending: null },
  },
  news: { items: [], total: 0, data: null, loaded: false, loading: false, limit: 50, sort: 'new', q: '', requestId: 0 },
  senders: { items: [], data: null, loaded: false, loading: false, q: '', domains: null, requestId: 0 },
  archive: {
    status: null, loaded: false, folder: '', q: '', messages: null, detail: null,
    filters: { class: '', onlyErrors: false, hideEmpty: true },
    analysis: { status: null, report: null, loaded: false, view: 'report', category: '', minImportance: 0, items: null, accounts: null, accountsSummary: null, contracts: null, contractsSummary: null, workDomain: false },
  },
  sync: { running: false, status: null },
  live: { enabled: false, source: null },
  timers: {},
};

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

const LINK_STATUS = {
  unchecked: ['не проверена', 'gray'],
  checking: ['проверяется…', 'blue'],
  ok: ['доступна', 'green'],
  auth: ['требует входа', 'yellow'],
  broken: ['не найдена', 'red'],
  error: ['ошибка', 'red'],
};

const KIND_LABELS = {
  table: 'XLS', image: 'IMG', video: 'VID', pdf: 'PDF',
  doc: 'DOC', archive: 'ZIP', other: 'FILE',
};

const EVENT_TYPES = {
  start: 'старт', end: 'окончание', montage: 'монтаж', demontage: 'демонтаж',
  approval: 'согласование', deadline: 'дедлайн', meeting: 'встреча', other: 'событие',
};

const SIGNAL_TYPES = {
  missing_layout: ['нет макета', 'red'],
  missing_creative: ['нет креатива', 'red'],
  not_sent: ['не прислали', 'red'],
  launch_question: ['вопрос о запуске', 'blue'],
  launch_problem: ['проблема запуска', 'red'],
  other: ['сигнал', 'blue'],
};

function signalList(types) {
  if (!types) return [];
  const raw = Array.isArray(types) ? types : String(types).split(',');
  const seen = [];
  for (const item of raw) {
    const type = String(item || '').trim();
    if (type && !seen.includes(type)) seen.push(type);
  }
  return seen;
}

function signalBadge(type) {
  const [label, color] = SIGNAL_TYPES[type] || SIGNAL_TYPES.other;
  return `<span class="badge ${color} signal-badge">⚑ ${esc(label)}</span>`;
}

function signalBadges(types) {
  return signalList(types).map(signalBadge).join('');
}

function renderSignalRows(signals) {
  return (signals || []).map((signal) => {
    const [label, color] = SIGNAL_TYPES[signal.type] || SIGNAL_TYPES.other;
    return `<div class="signal-row">
      <span class="badge ${color} signal-badge">⚑ ${esc(label)}</span>
      <div class="signal-body">
        ${signal.quote ? `<div class="signal-quote">${esc(signal.quote)}</div>` : ''}
        ${signal.comment ? `<div class="signal-comment">${esc(signal.comment)}</div>` : ''}
      </div>
    </div>`;
  }).join('');
}

const MONTHS_SHORT = ['янв', 'фев', 'мар', 'апр', 'мая', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек'];

function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}

function safeUrl(url) {
  return /^https?:\/\//i.test(url || '') ? url : '#';
}

async function api(path, options = {}) {
  const opts = { ...options, headers: { ...(options.headers || {}) } };
  if (opts.body !== undefined && typeof opts.body !== 'string') {
    opts.body = JSON.stringify(opts.body);
    opts.headers['Content-Type'] = 'application/json';
  }
  const response = await fetch(path, opts);
  let data = null;
  try { data = await response.json(); } catch (e) { /* ignore */ }
  if (!response.ok) {
    const message = (data && (data.detail || data.error || data.message)) || `HTTP ${response.status}`;
    throw new Error(message);
  }
  return data;
}

let toastTimer = null;
function toast(message, kind = '') {
  const el = $('#toast');
  if (!el) return;
  el.textContent = message;
  el.className = `toast show ${kind}`;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.className = `toast ${kind}`; }, 4200);
}

function formatBytes(bytes) {
  let value = Number(bytes || 0);
  for (const unit of ['Б', 'КБ', 'МБ', 'ГБ']) {
    if (value < 1024 || unit === 'ГБ') {
      return unit === 'Б' ? `${Math.round(value)} Б` : `${value.toFixed(1)} ${unit}`;
    }
    value /= 1024;
  }
  return `${value.toFixed(1)} ГБ`;
}

function formatDate(value) {
  if (!value) return '—';
  const raw = String(value);
  if (/^\d{4}-\d{2}-\d{2}$/.test(raw)) {
    const [year, month, day] = raw.split('-');
    return `${day}.${month}.${year}`;
  }
  const parsed = new Date(raw);
  if (Number.isNaN(parsed.getTime())) return raw;
  return parsed.toLocaleString('ru-RU', {
    day: '2-digit', month: '2-digit', year: 'numeric',
    hour: '2-digit', minute: '2-digit',
  });
}

function formatDateOnly(value) {
  if (!value) return '—';
  const raw = String(value);
  if (/^\d{4}-\d{2}-\d{2}$/.test(raw)) {
    const [year, month, day] = raw.split('-');
    return `${day}.${month}.${year}`;
  }
  const parsed = new Date(raw);
  if (Number.isNaN(parsed.getTime())) return raw;
  return parsed.toLocaleDateString('ru-RU');
}

function formatDateTimeShort(value) {
  const match = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/.exec(String(value || ''));
  if (!match) return String(value || '');
  return `${match[3]}.${match[2]}.${match[1].slice(2)} ${match[4]}:${match[5]}`;
}

function formatDayMonth(isoDate) {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(isoDate || '');
  if (!match) return ['—', ''];
  return [String(Number(match[3])), MONTHS_SHORT[Number(match[2]) - 1] || ''];
}

function isoLocalDate(dateObj) {
  const year = dateObj.getFullYear();
  const month = String(dateObj.getMonth() + 1).padStart(2, '0');
  const day = String(dateObj.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}

function analysisStatusBadge(status) {
  if (status === 'running') return '<span class="badge blue"><span class="spinner"></span>анализируется</span>';
  if (status === 'pending') return '<span class="badge gray">в очереди</span>';
  if (status === 'error') return '<span class="badge red">ошибка анализа</span>';
  if (status === 'skipped') return '<span class="badge gray">пропущено (не рекламное)</span>';
  return '';
}

function linkStatusBadge(status) {
  const [label, color] = LINK_STATUS[status] || LINK_STATUS.unchecked;
  return `<span class="badge ${color}">${esc(label)}</span>`;
}

function eventTypeLabel(type) {
  return EVENT_TYPES[type] || type || 'событие';
}

/* ---------- filters ---------- */
function readFilters() {
  state.filters.q = $('#search').value.trim();
  state.filters.client = $('#filter-client').value;
  state.filters.manager = $('#filter-manager').value;
  state.filters.category = $('#filter-category').value;
  state.filters.folder = $('#filter-folder').value;
  state.filters.date_from = $('#filter-date-from').value;
  state.filters.date_to = $('#filter-date-to').value;
  state.filters.has_attachments = $('#filter-attachments').checked;
  state.filters.has_links = $('#filter-links').checked;
  state.filters.is_sent = $('#filter-sent').checked;
  state.filters.signal_type = $('#filter-signal').value;
  state.filters.from_email = '';
  scheduleUiStateSave();
}

function fillSelect(selector, values, placeholder, filterKey) {
  const el = $(selector);
  if (!el) return;
  const current = state.filters[filterKey] || '';
  const options = [`<option value="">${esc(placeholder)}</option>`]
    .concat((values || []).map((value) => `<option value="${esc(value)}">${esc(value)}</option>`));
  el.innerHTML = options.join('');
  el.value = current;
  if (el.value !== current) el.value = '';
}

async function loadFilters() {
  try {
    const data = await api('/api/filters');
    fillSelect('#filter-client', data.clients, 'Все клиенты', 'client');
    fillSelect('#filter-manager', data.managers, 'Все менеджеры', 'manager');
    fillSelect('#filter-category', data.categories, 'Все категории', 'category');
    fillSelect('#filter-folder', data.folders, 'Все папки', 'folder');
  } catch (error) {
    console.error(error);
  }
}

/* ---------- emails list ---------- */
function renderEmailCard(item) {
  const active = Number(item.id) === Number(state.selectedId) ? ' active' : '';
  const badges = [];
  if (item.is_sent) badges.push('<span class="badge sent">Отправлено</span>');
  badges.push(...signalList(item.signal_types).map(signalBadge));
  if (item.client) badges.push(`<span class="badge accent">${esc(item.client)}</span>`);
  if (item.brand && item.brand !== item.client) badges.push(`<span class="badge purple">${esc(item.brand)}</span>`);
  if (item.campaign) badges.push(`<span class="badge blue">${esc(item.campaign)}</span>`);
  if (item.category) {
    const catColor = /соглас|утвержд|работ/i.test(item.category) ? 'blue' : 'gray';
    badges.push(`<span class="badge ${catColor}">${esc(item.category)}</span>`);
  }

  const summary = item.summary || item.snippet || '';
  const meta = [];
  if (item.attachment_count) meta.push(`<span class="card-meta">📎 ${item.attachment_count}</span>`);
  if (item.link_count) meta.push(`<span class="card-meta">🔗 ${item.link_count}</span>`);
  if (item.thread_count > 1) meta.push(`<span class="card-meta">🧵 ${item.thread_count}</span>`);

  return `<article class="email-card${active}${item.is_sent ? ' is-sent' : ''}" data-id="${item.id}">
    <div class="card-top">
      <span class="card-date">${esc(item.date_iso ? formatDateTimeShort(item.date_iso) : (item.date_display || ''))}</span>
      ${item.analysis_status !== 'done' ? `<span class="card-status">${analysisStatusBadge(item.analysis_status)}</span>` : ''}
    </div>
    <div class="card-from">${esc(item.from_name || item.from_email || '')}</div>
    <div class="card-subject">${esc(item.subject || '(без темы)')}</div>
    ${summary ? `<div class="card-summary">${esc(summary)}</div>` : ''}
    ${badges.length ? `<div class="card-badges">${badges.join('')}</div>` : ''}
    ${meta.length ? `<div class="card-footer">${meta.join('')}</div>` : ''}
  </article>`;
}

function renderEmailList() {
  const list = $('#email-list');
  const items = state.emails.items;
  const summary = $('#list-summary');
  const fromChip = state.filters.from_email
    ? `<button class="filter-chip" type="button" data-action="clear-from-filter" title="Снять фильтр по адресу">от: ${esc(state.filters.from_email)} ×</button>`
    : '';
  if (summary) {
    summary.innerHTML = (state.emails.total
      ? `<span>Найдено: ${state.emails.total} · показано ${items.length}</span>`
      : '') + fromChip;
  }

  if (!items.length) {
    list.innerHTML = `<div class="empty-state">
      <div class="empty-icon">⌕</div>
      <h2>Писем не найдено</h2>
      <p>Измените фильтры или запустите синхронизацию почты.</p>
    </div>`;
    $('#list-footer').innerHTML = '';
    return;
  }

  list.innerHTML = items.map(renderEmailCard).join('');
  const footer = $('#list-footer');
  footer.innerHTML = '';
  if (!state.emails.done) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn btn-load';
    button.textContent = 'Показать ещё';
    button.addEventListener('click', () => loadEmails(false));
    footer.appendChild(button);
  }
}

async function loadEmails(reset = true) {
  const requestId = ++state.emails.requestId;
  state.emails.loading = true;
  if (reset) {
    state.emails.items = [];
    state.emails.total = 0;
    state.emails.done = false;
    $('#email-list').innerHTML = '<div class="loading-line"><span class="spinner"></span>Загрузка писем…</div>';
  }
  try {
    const params = new URLSearchParams();
    for (const [key, value] of Object.entries(state.filters)) {
      if (typeof value === 'boolean') {
        if (value) params.set(key, 'true');
      } else if (value) {
        params.set(key, value);
      }
    }
    params.set('limit', '30');
    params.set('offset', String(reset ? 0 : state.emails.items.length));
    const data = await api(`/api/emails?${params.toString()}`);
    if (requestId !== state.emails.requestId) return;
    state.emails.items = reset ? data.items : state.emails.items.concat(data.items);
    state.emails.total = data.total;
    state.emails.done = state.emails.items.length >= data.total;
    renderEmailList();
    if (reset) $('#email-list').scrollTop = 0;
  } catch (error) {
    if (requestId === state.emails.requestId) {
      $('#email-list').innerHTML = `<div class="empty-state"><p>Не удалось загрузить письма: ${esc(error.message)}</p></div>`;
    }
  } finally {
    if (requestId === state.emails.requestId) state.emails.loading = false;
  }
}

/* ---------- detail ---------- */
function renderLinks(links) {
  if (!links || !links.length) {
    return `<div class="detail-section">
      <h3 class="section-title">Ссылки <span class="count">0</span></h3>
      <p class="hint">Ссылок в письме нет.</p>
    </div>`;
  }
  const rows = links.map((link) => {
    const status = link.status || 'unchecked';
    const title = link.final_url && link.final_url !== link.url
      ? ` title="Итоговый адрес: ${esc(link.final_url)}"` : '';
    const error = link.error ? ` · ${esc(link.error)}` : '';
    return `<div class="link-row" data-link-row="${link.id}">
      <div class="link-main">
        <a class="link-url" href="${esc(safeUrl(link.url))}" target="_blank" rel="noopener noreferrer"${title}>${esc(link.url)}</a>
        <div class="link-domain">${esc(link.domain || '')}${error}</div>
      </div>
      <span class="link-code">${link.http_code ? `HTTP ${link.http_code}` : ''}</span>
      <span class="link-status">${linkStatusBadge(status)}</span>
      <button class="btn btn-sm" type="button" data-action="check-link" data-id="${link.id}">${status === 'unchecked' ? 'Проверить' : 'Повторить'}</button>
    </div>`;
  }).join('');
  return `<div class="detail-section">
    <h3 class="section-title">Ссылки <span class="count">${links.length}</span> <span class="hint">— проверяются без скачивания</span></h3>
    <div class="links-list">${rows}</div>
  </div>`;
}

function renderAttachments(attachments) {
  if (!attachments || !attachments.length) {
    return `<div class="detail-section">
      <h3 class="section-title">Вложения <span class="count">0</span></h3>
      <p class="hint">Вложений нет.</p>
    </div>`;
  }
  const cards = attachments.map((att) => {
    const kind = att.kind || 'other';
    const label = KIND_LABELS[kind] || 'FILE';
    let preview;
    if (att.path && kind === 'image') {
      preview = `<a class="attachment-preview" href="/api/attachments/${att.id}" target="_blank" rel="noopener"><img src="/api/attachments/${att.id}/thumb" loading="lazy" alt=""></a>`;
    } else if (att.path && kind === 'video') {
      preview = `<div class="attachment-preview"><video controls preload="metadata" src="/api/attachments/${att.id}"></video></div>`;
    } else {
      preview = `<div class="attachment-preview"><div class="attachment-icon ${esc(kind)}">${esc(label)}</div></div>`;
    }
    const actions = [];
    if (att.path) {
      actions.push(`<a class="btn btn-sm" href="/api/attachments/${att.id}" target="_blank" rel="noopener">Открыть</a>`);
      actions.push(`<a href="/api/attachments/${att.id}?download=1">Скачать</a>`);
    } else {
      actions.push('<span class="badge yellow">не скачано</span>');
    }
    if (att.is_inline) actions.push('<span class="badge gray">inline</span>');
    return `<div class="attachment-card">
      ${preview}
      <div class="attachment-body">
        <div class="attachment-name">${esc(att.filename || 'файл')}</div>
        <div class="attachment-meta">${esc(label)} · ${esc(formatBytes(att.size))}${att.content_type ? ` · ${esc(att.content_type)}` : ''}</div>
        <div class="attachment-actions">${actions.join('')}</div>
      </div>
    </div>`;
  }).join('');
  return `<div class="detail-section">
    <h3 class="section-title">Вложения <span class="count">${attachments.length}</span></h3>
    <div class="attachment-grid">${cards}</div>
  </div>`;
}

function renderEvents(events) {
  if (!events || !events.length) return '';
  const rows = events.map((event) => `<div class="event-row">
    <span class="event-date">${esc(formatDateOnly(event.event_date))}</span>
    <span class="event-title">${esc(event.title || '')}${event.description ? ` <span class="hint">— ${esc(event.description)}</span>` : ''}</span>
    <span class="event-type">${esc(event.event_type || '')}</span>
  </div>`).join('');
  return `<div class="detail-section">
    <h3 class="section-title">События и сроки <span class="count">${events.length}</span></h3>
    <div class="events-list">${rows}</div>
  </div>`;
}

function renderThreadSummary(summary) {
  const parts = ['<div class="analysis-block">'];
  parts.push(`<h4>Анализ цепочки</h4><p>${esc(summary.summary || '')}</p>`);
  if (summary.replies_analysis) {
    parts.push(`<h4>Наши ответы (Отправленные)</h4><div class="replies-analysis">${esc(summary.replies_analysis)}</div>`);
  }
  if (summary.signals && summary.signals.length) {
    parts.push(`<h4>Сигналы: макеты, креативы, запуск</h4><div class="signals-list">${renderSignalRows(summary.signals)}</div>`);
  }
  if (summary.timeline && summary.timeline.length) {
    parts.push(`<h4>Хронология</h4><div class="analysis-timeline">${summary.timeline.map((item) => `
      <div class="analysis-timeline-row"><span class="analysis-timeline-date">${esc(item.date || '')}</span><span>${esc(item.event || '')}</span></div>
    `).join('')}</div>`);
  }
  const listBlock = (title, items) => {
    if (!items || !items.length) return '';
    return `<h4>${esc(title)}</h4><ul class="analysis-list">${items.map((item) => `<li>${esc(item)}</li>`).join('')}</ul>`;
  };
  parts.push(listBlock('Решения', summary.decisions));
  parts.push(listBlock('Открытые вопросы', summary.open_questions));
  parts.push(listBlock('Следующие шаги', summary.next_actions));
  if (summary.key_dates && summary.key_dates.length) {
    parts.push(`<h4>Ключевые даты</h4><ul class="analysis-list">${summary.key_dates.map((item) => `<li><b>${esc(item.date || '')}</b> — ${esc(item.what || '')}</li>`).join('')}</ul>`);
  }
  parts.push(`<div class="model-meta">Модель: ${esc(summary.model || '')}${summary.updated_at ? ` · обновлено ${esc(formatDate(summary.updated_at))}` : ''}</div>`);
  parts.push('</div>');
  return parts.join('');
}

function renderThread(email) {
  const thread = email.thread || [];
  const messages = thread.map((msg) => {
    const tags = [];
    if (msg.is_sent) tags.push('<span class="badge sent">Отправлено</span>');
    tags.push(...signalList(msg.signal_types).map(signalBadge));
    return `<button type="button" class="thread-msg${Number(msg.id) === Number(email.id) ? ' active' : ''}${msg.is_sent ? ' is-sent' : ''}" data-action="open-email" data-id="${msg.id}">
    <div class="thread-msg-top"><span>${esc(msg.from_name || msg.from_email || '')}</span><span>${esc(msg.date_iso ? formatDateTimeShort(msg.date_iso) : (msg.date_display || ''))}</span></div>
    <div class="thread-msg-subject">${esc(msg.subject || '(без темы)')}</div>
    <div class="thread-msg-snippet">${esc(msg.summary || msg.snippet || '')}</div>
    ${tags.length ? `<div class="thread-msg-badges">${tags.join('')}</div>` : ''}
  </button>`;
  }).join('');

  let modelOptions = `<option value="${esc(state.models.thread)}">${esc(state.models.thread)} — быстрый анализ</option>`;
  if (state.models.thread_deep && state.models.thread_deep !== state.models.thread) {
    modelOptions += `<option value="${esc(state.models.thread_deep)}">${esc(state.models.thread_deep)} — глубокий анализ (медленно, ~5 мин)</option>`;
  }
  const analysis = email.thread_summary ? renderThreadSummary(email.thread_summary) : '';
  return `<div class="detail-section" id="thread-section">
    <h3 class="section-title">Цепочка писем <span class="count">${thread.length}</span></h3>
    <div class="thread-list">${messages}</div>
    <div class="thread-summary">${analysis}</div>
    <div class="thread-controls">
      <select id="thread-model" class="select model-select" title="Модель для анализа цепочки">${modelOptions}</select>
      <button class="btn btn-primary btn-sm" type="button" data-action="analyze-thread" data-thread="${esc(email.thread_key)}">${email.thread_summary ? 'Обновить анализ цепочки' : 'Анализировать цепочку'}</button>
      <span class="hint">Локальная Ollama, без отправки в интернет</span>
    </div>
  </div>`;
}

function renderDetail(email, preserveScroll = false) {
  const pane = $('#detail-pane');
  const previousScroll = pane.scrollTop;
  const status = email.analysis_status || 'pending';

  let notice = '';
  if (status === 'pending' || status === 'running') {
    notice = `<div class="notice warn"><span>${status === 'running' ? '<span class="spinner"></span>Анализ письма ещё идёт…' : 'Письмо в очереди на анализ.'}</span><span class="spacer"></span><button class="btn btn-sm" type="button" data-action="analyze-email" data-id="${email.id}">Проанализировать сейчас</button></div>`;
  } else if (status === 'error') {
    notice = `<div class="notice error"><span>Ошибка анализа: ${esc(email.analysis_error || 'не удалось разобрать письмо')}</span><span class="spacer"></span><button class="btn btn-sm" type="button" data-action="analyze-email" data-id="${email.id}">Повторить анализ</button></div>`;
  }

  const badges = [];
  if (email.is_sent) badges.push('<span class="badge sent">Отправлено</span>');
  badges.push(...signalList(email.signal_types).map(signalBadge));
  if (email.client) badges.push(`<span class="badge accent">${esc(email.client)}</span>`);
  if (email.brand && email.brand !== email.client) badges.push(`<span class="badge purple">${esc(email.brand)}</span>`);
  if (email.campaign) badges.push(`<span class="badge blue">${esc(email.campaign)}</span>`);
  if (email.category) badges.push(`<span class="badge gray">${esc(email.category)}</span>`);
  if (status !== 'done') badges.push(analysisStatusBadge(status));

  const header = `<div class="detail-header">
    <button class="btn btn-sm detail-back" type="button" data-action="close-detail">← Назад к списку</button>
    <h2 class="detail-subject">${esc(email.subject || '(без темы)')}</h2>
    <div class="detail-meta">
      <span><b>От:</b> ${esc(email.from_name || '')} &lt;${esc(email.from_email || '')}&gt;</span>
      <span><b>Кому:</b> ${esc(email.to_addrs || '—')}</span>
      <span><b>Дата:</b> ${esc(email.date_iso ? formatDateTimeShort(email.date_iso) : (email.date_display || ''))}</span>
      <span><b>Папка:</b> ${esc(email.folder || '')}</span>
    </div>
    <div class="detail-badges">
      ${badges.join('')}
      <button class="btn btn-sm" type="button" data-action="analyze-email" data-id="${email.id}">${status === 'done' ? 'Переанализировать' : 'Анализировать'}</button>
    </div>
  </div>`;

  const summaryText = email.summary || email.snippet || 'Краткое содержание пока не готово.';
  const summarySection = `<div class="detail-section">
    <h3 class="section-title">Краткое содержание и осмысление</h3>
    <div class="summary-box${email.summary ? '' : ' empty'}">${esc(summaryText)}</div>
  </div>`;

  const confidence = email.confidence != null ? `${Math.round(Number(email.confidence) * 100)}%` : '';
  const fields = [
    ['Клиент', email.client],
    ['Бренд', email.brand],
    ['Акция', email.campaign],
    ['Менеджер', email.manager],
    ['Старт размещения', email.planned_start ? formatDateOnly(email.planned_start) : ''],
    ['Окончание', email.planned_end ? formatDateOnly(email.planned_end) : ''],
    ['Категория', email.category],
    ['Уверенность', confidence],
  ];
  const fieldHtml = fields.map(([label, value], index) => `<div class="field${index === 2 ? ' wide' : ''}">
    <div class="field-label">${esc(label)}</div>
    <div class="field-value${value ? '' : ' muted'}">${esc(value || '—')}</div>
  </div>`).join('');
  const fieldsSection = `<div class="detail-section">
    <h3 class="section-title">Ключевые данные</h3>
    <div class="field-grid">${fieldHtml}</div>
  </div>`;

  const points = Array.isArray(email.key_points) ? email.key_points : [];
  const pointsSection = points.length ? `<div class="detail-section">
    <h3 class="section-title">Ключевые тезисы</h3>
    <ul class="key-points">${points.map((point) => `<li>${esc(point)}</li>`).join('')}</ul>
  </div>` : '';

  const actionSection = email.action ? `<div class="detail-section">
    <div class="action-box"><b>Что нужно сделать</b>${esc(email.action)}</div>
  </div>` : '';

  const signals = Array.isArray(email.signals) ? email.signals : [];
  const signalsHint = email.is_sent ? ' — в том числе наш ответ из «Отправленные»' : '';
  const signalsSection = signals.length ? `<div class="detail-section">
    <h3 class="section-title">Сигналы: макеты, креативы, запуск <span class="count">${signals.length}</span> <span class="hint">${signalsHint}</span></h3>
    <div class="signals-list">${renderSignalRows(signals)}</div>
  </div>` : '';

  const body = email.body_text || '';
  const bodySection = body ? `<div class="detail-section compact">
    <details class="email-text">
      <summary>Текст письма</summary>
      <pre class="email-body">${esc(body.slice(0, 30000))}${body.length > 30000 ? '\n\n… (текст обрезан)' : ''}</pre>
    </details>
  </div>` : '';

  pane.innerHTML = `<div class="detail-inner">
    ${notice}
    ${header}
    ${summarySection}
    ${fieldsSection}
    ${pointsSection}
    ${actionSection}
    ${signalsSection}
    ${renderLinks(email.links)}
    ${renderAttachments(email.attachments)}
    ${renderEvents(email.events)}
    ${renderThread(email)}
    ${bodySection}
  </div>`;
  pane.scrollTop = preserveScroll ? previousScroll : 0;
}

async function openEmail(id) {
  try {
    const email = await api(`/api/emails/${id}`);
    state.selectedId = Number(id);
    state.detail = email;
    $$('.email-card').forEach((card) => {
      card.classList.toggle('active', Number(card.dataset.id) === Number(id));
    });
    switchView('emails');
    renderDetail(email, false);
    $('#detail-pane').classList.add('open');
    history.replaceState(null, '', `#email=${id}`);
  } catch (error) {
    toast(`Не удалось открыть письмо: ${error.message}`, 'error');
  }
}

async function checkLink(linkId, button) {
  if (button) {
    button.disabled = true;
    button.innerHTML = '<span class="spinner"></span>';
  }
  try {
    const data = await api(`/api/links/${linkId}/check`, { method: 'POST' });
    if (state.detail && state.detail.links) {
      const index = state.detail.links.findIndex((link) => Number(link.id) === Number(linkId));
      if (index >= 0) state.detail.links[index] = data.link;
      renderDetail(state.detail, true);
    }
    toast('Ссылка проверена', 'success');
  } catch (error) {
    toast(`Ошибка проверки ссылки: ${error.message}`, 'error');
    if (button) {
      button.disabled = false;
      button.textContent = 'Повторить';
    }
  }
}

async function reanalyzeEmail(id, button) {
  if (button) {
    button.disabled = true;
    button.innerHTML = '<span class="spinner"></span>Анализ…';
  }
  try {
    const data = await api(`/api/emails/${id}/analyze`, { method: 'POST', body: {} });
    if (data.email) {
      state.detail = data.email;
      renderDetail(state.detail, true);
    }
    if (data.ok) toast('Анализ обновлён', 'success');
    else toast(`Анализ не удался: ${data.error || 'неизвестная ошибка'}`, 'error');
    loadEmails(true);
    loadStats();
  } catch (error) {
    toast(`Ошибка анализа: ${error.message}`, 'error');
    if (button) button.disabled = false;
  }
}

async function analyzeThread(threadKey, button) {
  const select = $('#thread-model');
  const model = select ? select.value : '';
  if (button) {
    button.disabled = true;
    button.innerHTML = '<span class="spinner"></span>Анализирую цепочку…';
  }
  try {
    const params = new URLSearchParams({ thread_key: threadKey });
    const data = await api(`/api/threads/analyze?${params.toString()}`, {
      method: 'POST',
      body: { model },
    });
    if (!data.ok) throw new Error(data.error || 'не удалось проанализировать');
    if (state.detail) {
      state.detail.thread_summary = data.summary;
      renderDetail(state.detail, true);
      const section = $('#thread-section');
      if (section) section.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
    toast('Цепочка проанализирована', 'success');
  } catch (error) {
    toast(`Ошибка анализа цепочки: ${error.message}`, 'error');
    if (button) {
      button.disabled = false;
      button.textContent = 'Повторить анализ';
    }
  }
}

/* ---------- stats & sync ---------- */
async function loadStats() {
  try {
    const stats = await api('/api/stats');
    $('#tab-emails-count').textContent = stats.emails_total || '';
    $('#tab-reminders-count').textContent = stats.events_upcoming || '';
    $('#tab-threads-count').textContent = stats.threads || '';
    state.models = {
      email: stats.model_email || state.models.email,
      thread: stats.model_thread || state.models.thread,
      thread_deep: stats.model_thread_deep || state.models.thread_deep,
    };
    const ollama = $('#ollama-status');
    if (ollama) {
      ollama.className = `ollama-status ${stats.ollama_ok ? 'ok' : 'off'}`;
      ollama.innerHTML = `<span class="dot"></span>${stats.ollama_ok ? `Ollama: ${esc(stats.model_email)}` : 'Ollama недоступна'}`;
    }
  } catch (error) {
    console.error(error);
  }
}

function renderSyncStatus(data) {
  const pill = $('#sync-status');
  const text = pill.querySelector('.sync-text');
  const button = $('#sync-btn');
  pill.className = 'sync-pill';
  if (data.running) {
    pill.classList.add('running');
    text.textContent = data.message || 'Синхронизация…';
    button.disabled = true;
    button.innerHTML = '<span class="spinner"></span>Синхронизация';
    return;
  }
  button.disabled = false;
  button.textContent = 'Синхронизировать';
  if (data.last_sync_status === 'error' || data.error) {
    pill.classList.add('error');
    text.textContent = data.last_sync_message || data.error || 'Ошибка синхронизации';
  } else if (data.last_sync_finished) {
    pill.classList.add('ok');
    text.textContent = `Синхронизировано: ${formatDate(data.last_sync_finished)}`;
  } else {
    text.textContent = 'Синхронизация ещё не выполнялась';
  }
}

async function pollSync() {
  clearTimeout(state.timers.sync);
  state.timers.sync = null;
  let data;
  try {
    data = await api('/api/sync/status');
  } catch (error) {
    state.timers.sync = setTimeout(pollSync, 5000);
    return;
  }
  applySyncStatus(data);
  if (!state.live.enabled) {
    state.timers.sync = setTimeout(pollSync, data.running ? 2000 : 10000);
  }
}

function applySyncStatus(data) {
  state.sync.status = data;
  const wasRunning = state.sync.running;
  state.sync.running = Boolean(data.running);
  renderSyncStatus(data);
  if (wasRunning && !data.running) {
    toast(data.last_sync_status === 'error' ? 'Синхронизация завершилась с ошибкой' : 'Синхронизация завершена',
      data.last_sync_status === 'error' ? 'error' : 'success');
    loadFilters();
    loadStats();
    loadEmails(true);
    state.reminders.loaded = false;
    state.threads.items = [];
    state.threads.done = false;
    if (state.view === 'reminders') loadReminders();
    if (state.view === 'threads') loadThreads(true);
  }
}

async function triggerSync() {
  try {
    const data = await api('/api/sync', { method: 'POST' });
    if (!data.started) toast('Синхронизация уже идёт');
    else toast('Синхронизация запущена');
    state.sync.running = Boolean(data.status && data.status.running);
    renderSyncStatus(data.status || {});
    if (!state.live.enabled) {
      clearTimeout(state.timers.sync);
      state.timers.sync = setTimeout(pollSync, 1000);
    }
  } catch (error) {
    toast(`Не удалось запустить синхронизацию: ${error.message}`, 'error');
  }
}

/* ---------- живые события сервера (SSE) и уведомления ---------- */
function startFallbackPolling() {
  if (!state.timers.sync) pollSync();
  if (!state.timers.stats) state.timers.stats = setInterval(loadStats, 30000);
}

function stopFallbackPolling() {
  clearTimeout(state.timers.sync);
  state.timers.sync = null;
  clearInterval(state.timers.stats);
  state.timers.stats = null;
}

function setupLiveEvents() {
  if (!('EventSource' in window) || state.live.source) return;
  const source = new EventSource('/api/events');
  state.live.source = source;
  source.addEventListener('open', () => {
    state.live.enabled = true;
    stopFallbackPolling();
    setNotifyStatus();
  });
  source.addEventListener('error', () => {
    // Браузер сам переподключится; на время обрыва возвращаем лёгкий опрос.
    state.live.enabled = false;
    startFallbackPolling();
  });
  source.addEventListener('sync', (event) => {
    try {
      const data = JSON.parse(event.data);
      applySyncStatus(data.status || {});
    } catch (error) { console.warn(error); }
  });
  source.addEventListener('new_emails', (event) => {
    try {
      const data = JSON.parse(event.data);
      const count = Number(data.count || 0);
      if (!count) return;
      notifyNewEmails(count);
      toast(`Новые письма: ${count}`, 'success');
      loadStats();
      if (state.view === 'emails') loadEmails(true);
      state.reminders.loaded = false;
      state.threads.items = [];
      state.threads.done = false;
      if (state.view === 'reminders') loadReminders();
      if (state.view === 'threads') loadThreads(true);
      if (state.view === 'digest') loadDigestDay(state.digest.day.date || '');
      if (state.view === 'news') { state.news.loaded = false; loadNews(); }
      if (state.view === 'senders') { state.senders.loaded = false; loadSenders(); }
    } catch (error) { console.warn(error); }
  });
  source.addEventListener('analysis', () => {
    if (document.visibilityState === 'visible') loadStats();
  });
  source.addEventListener('archive', (event) => {
    try {
      const data = JSON.parse(event.data);
      const status = data.status || data;
      updateArchiveCount(status);
      if (state.view === 'archive') loadArchive();
    } catch (error) { console.warn(error); }
  });
}

function setNotifyStatus() {
  const button = $('#notify-btn');
  if (!button) return;
  if (!('Notification' in window)) {
    button.hidden = true;
    return;
  }
  const permission = Notification.permission;
  button.dataset.permission = permission;
  button.textContent = permission === 'granted' ? '🔔' : '🔕';
  button.classList.toggle('on', permission === 'granted');
  button.title = permission === 'granted'
    ? 'Уведомления включены'
    : permission === 'denied'
      ? 'Уведомления запрещены в настройках браузера'
      : 'Включить уведомления о новых письмах';
}

async function toggleNotifications() {
  if (!('Notification' in window)) {
    toast('Браузер не поддерживает уведомления', 'error');
    return;
  }
  if (Notification.permission === 'denied') {
    toast('Уведомления запрещены в настройках браузера', 'error');
    return;
  }
  if (Notification.permission === 'granted') {
    toast('Уведомления уже включены');
    return;
  }
  const permission = await Notification.requestPermission();
  setNotifyStatus();
  if (permission === 'granted') toast('Уведомления включены', 'success');
}

async function notifyNewEmails(count) {
  if (!('Notification' in window) || Notification.permission !== 'granted') return;
  const options = {
    body: `${count} ${pluralRu(count, 'новое письмо', 'новых письма', 'новых писем')}`,
    icon: '/static/icons/icon-192.png',
    badge: '/static/icons/icon-192.png',
    tag: 'letterai-new-mail',
    data: { url: '/' },
  };
  try {
    const registration = await navigator.serviceWorker.getRegistration();
    if (registration) await registration.showNotification('Почта', options);
    else new Notification('Почта', options);
  } catch (error) {
    console.warn('Уведомление не показано:', error);
  }
}

function setupServiceWorker() {
  if (!('serviceWorker' in navigator)) return;
  const hadController = Boolean(navigator.serviceWorker.controller);
  navigator.serviceWorker.addEventListener('controllerchange', () => {
    if (!hadController) return;
    toast('Приложение обновлено');
    setTimeout(() => window.location.reload(), 400);
  });
  navigator.serviceWorker.register('/sw.js').then((registration) => {
    // Автообновление без опроса: проверяем новую версию при возврате на страницу.
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible') registration.update().catch(() => undefined);
    });
  }).catch((error) => console.warn('Service worker не зарегистрирован:', error));
}

/* ---------- reminders ---------- */

/* Локальный поиск по открытой вкладке: все слова запроса должны встретиться
   в объекте элемента (тема, бренд, файлы, сигналы…); операторы вида
   «бренд:…» сводятся к значению, «дата:…» не фильтрует локально. */
function searchTerms(q) {
  const raw = (q || '').trim().toLowerCase().replace(/ё/g, 'е');
  if (!raw) return [];
  const terms = [];
  const phraseRe = /"([^"]+)"/g;
  let match;
  while ((match = phraseRe.exec(raw))) {
    const phrase = match[1].trim();
    if (phrase) terms.push(phrase);
  }
  const rest = raw.replace(/"[^"]*"/g, ' ');
  for (const token of rest.split(/\s+/).filter(Boolean)) {
    const operator = token.match(/^([a-zа-я]+):(.+)$/);
    if (operator) {
      const name = SEARCH_FIELD_ALIASES[operator[1]];
      if (!name) terms.push(token);
      else if (!['date', 'since', 'until'].includes(name)) {
        terms.push(operator[2].replace(/^["']|["']$/g, ''));
      }
      continue;
    }
    terms.push(token.replace(/^["']|["']$/g, ''));
  }
  return terms.filter((term) => term.length >= 2);
}

function matchesTabSearch(item, q) {
  const terms = searchTerms(q);
  if (!terms.length) return true;
  const haystack = JSON.stringify(item || {}).toLowerCase().replace(/ё/g, 'е');
  return terms.every((term) => haystack.includes(term));
}

function renderReminderCard(item) {
  const days = item.days_left;
  const cls = days < 0 ? 'overdue' : days === 0 ? 'today' : days <= 7 ? 'soon' : 'later';
  const [day, month] = formatDayMonth(item.event_date);
  const daysText = days < 0
    ? `просрочено на ${Math.abs(days)} дн.`
    : days === 0 ? 'сегодня' : days === 1 ? 'завтра' : `через ${days} дн.`;
  const meta = [];
  if (item.client) meta.push(`<span class="badge accent">${esc(item.client)}</span>`);
  if (item.event_type) meta.push(`<span class="badge gray">${esc(eventTypeLabel(item.event_type))}</span>`);
  return `<div class="reminder-card ${cls}">
    <div class="reminder-date">
      <div class="reminder-day">${esc(day)}</div>
      <div class="reminder-month">${esc(month)}</div>
    </div>
    <div class="reminder-body">
      <div class="reminder-title">${esc(item.title || 'Событие')}</div>
      <div class="reminder-meta">${meta.join('')}<span class="reminder-days ${cls}">${esc(daysText)}</span></div>
      <div class="reminder-subject">${esc(item.subject || '')}</div>
    </div>
    <div class="reminder-action">
      <button class="btn btn-sm" type="button" data-action="open-email" data-id="${item.email_id}">Открыть письмо</button>
    </div>
  </div>`;
}

function reminderTagColor(tag) {
  const value = String(tag || '').toLowerCase();
  if (/не прислали|нет макета|нет креатива|проблема запуска|алерт|ошибк|не работает/.test(value)) return 'red';
  if (/соглас|утвержд|работ|правк|дедлайн|вопрос|напомин/.test(value)) return 'blue';
  return 'gray';
}

function renderTaggedReminders(items) {
  if (!items || !items.length) return '';
  const cards = items.slice(0, 80).map((item) => `<div class="tagged-reminder">
    <div class="tagged-reminder-top">
      <span class="tagged-date">${esc(formatDateTimeShort(item.date_iso))}</span>
      ${item.brand ? `<span class="badge accent">${esc(item.brand)}</span>` : ''}
      ${item.is_sent ? '<span class="badge sent">отправленное</span>' : ''}
    </div>
    <div class="tagged-subject" title="${esc(item.subject)}">${esc(item.subject)}</div>
    <div class="tagged-tags">${(item.tags || []).map((tag) => `<span class="badge ${reminderTagColor(tag)}">${esc(tag)}</span>`).join('')}</div>
    <button class="btn btn-sm btn-ghost" type="button" data-action="open-email" data-id="${item.email_id}">Открыть письмо</button>
  </div>`).join('');
  return `<div class="reminder-group">
    <h3 class="reminder-group-title tagged">Письма с тегами <span class="count">${items.length}</span></h3>
    <p class="hint">Согласование, в работу, утверждение, не прислали и алерты по макетам/запуску — из «Входящих» и «Экранов» от albion.su</p>
    <div class="tagged-grid">${cards}</div>
  </div>`;
}

function renderReminders(items, tagged) {
  const q = state.reminders.q || '';
  if (q) {
    items = (items || []).filter((item) => matchesTabSearch(item, q));
    tagged = (tagged || []).filter((item) => matchesTabSearch(item, q));
  }
  const groups = { overdue: [], today: [], tomorrow: [], week: [], later: [] };
  for (const item of items) {
    const days = item.days_left;
    if (days == null) continue;
    if (days < 0) groups.overdue.push(item);
    else if (days === 0) groups.today.push(item);
    else if (days === 1) groups.tomorrow.push(item);
    else if (days <= 7) groups.week.push(item);
    else groups.later.push(item);
  }
  const defs = [
    ['overdue', 'Просрочено', 'overdue'],
    ['today', 'Сегодня', 'today'],
    ['tomorrow', 'Завтра', 'soon'],
    ['week', 'На этой неделе', 'soon'],
    ['later', 'Позже', 'later'],
  ];
  const html = defs.filter(([key]) => groups[key].length).map(([key, label, cls]) => `
    <div class="reminder-group">
      <h3 class="reminder-group-title ${cls}">${esc(label)} <span class="count">${groups[key].length}</span></h3>
      <div class="reminder-cards">${groups[key].map(renderReminderCard).join('')}</div>
    </div>
  `).join('');
  $('#reminders-list').innerHTML = renderTaggedReminders(tagged) + (html || `<div class="empty-state">
    <div class="empty-icon">🔔</div>
    <h2>${q ? 'Напоминаний по запросу нет' : 'Напоминаний нет'}</h2>
    <p>${q ? 'Попробуйте изменить запрос или очистить поле поиска.' : 'События появятся после анализа писем.'}</p>
  </div>`);
}

async function loadReminders() {
  const list = $('#reminders-list');
  list.innerHTML = '<div class="loading-line"><span class="spinner"></span>Загрузка напоминаний…</div>';
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const from = new Date(today);
  from.setDate(from.getDate() - 30);
  const to = new Date(today);
  to.setDate(to.getDate() + state.reminders.days);
  const params = new URLSearchParams({
    from: isoLocalDate(from),
    to: isoLocalDate(to),
    include_overdue: 'true',
  });
  try {
    const data = await api(`/api/reminders?${params.toString()}`);
    state.reminders.loaded = true;
    state.reminders.data = { items: data.items || [], tagged: data.tagged || [] };
    renderReminders(data.items || [], data.tagged || []);
  } catch (error) {
    list.innerHTML = `<div class="empty-state"><p>Не удалось загрузить напоминания: ${esc(error.message)}</p></div>`;
  }
}

/* ---------- threads list ---------- */
function renderThreads() {
  const list = $('#threads-list');
  const footer = $('#threads-footer');
  if (!state.threads.items.length) {
    list.innerHTML = `<div class="empty-state">
      <div class="empty-icon">🧵</div>
      <h2>Цепочек не найдено</h2>
      <p>Попробуйте изменить поисковый запрос.</p>
    </div>`;
    footer.innerHTML = '';
    return;
  }
  list.innerHTML = state.threads.items.map((thread) => {
    const clients = (thread.clients || '').split(',').filter(Boolean);
    const badges = [];
    if (thread.sent_count) badges.push(`<span class="badge sent">Отправлено: ${thread.sent_count}</span>`);
    badges.push(...signalList(thread.signal_types).map(signalBadge));
    badges.push(...clients.map((client) => `<span class="badge accent">${esc(client)}</span>`));
    const summary = thread.thread_summary
      ? `<div class="thread-card-summary">${esc(thread.thread_summary)}</div>`
      : '<div class="thread-card-summary" style="color:var(--muted)">Анализ цепочки ещё не делался</div>';
    return `<div class="thread-card" data-latest-email="${thread.latest_email_id}">
      <div class="thread-card-top">
        <div>
          <div class="thread-card-subject">${esc(thread.subject || '(без темы)')}</div>
          <div class="thread-card-meta">
            <span>Писем: ${thread.message_count}</span>
            <span>Последнее: ${esc(formatDateTimeShort(thread.last_date))}</span>
          </div>
        </div>
        <span class="badge gray">${thread.message_count}</span>
      </div>
      ${badges.length ? `<div class="thread-card-badges">${badges.join('')}</div>` : ''}
      ${summary}
    </div>`;
  }).join('');
  footer.innerHTML = '';
  if (!state.threads.done) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn btn-load';
    button.textContent = 'Показать ещё';
    button.addEventListener('click', () => loadThreads(false));
    footer.appendChild(button);
  }
}

async function loadThreads(reset = true) {
  const requestId = ++state.threads.requestId;
  state.threads.loading = true;
  if (reset) {
    state.threads.items = [];
    state.threads.total = 0;
    state.threads.done = false;
    $('#threads-list').innerHTML = '<div class="loading-line"><span class="spinner"></span>Загрузка цепочек…</div>';
  }
  try {
    const params = new URLSearchParams({
      limit: '30',
      offset: String(reset ? 0 : state.threads.items.length),
    });
    if (state.threads.q) params.set('q', state.threads.q);
    const data = await api(`/api/threads?${params.toString()}`);
    if (requestId !== state.threads.requestId) return;
    state.threads.items = reset ? data.items : state.threads.items.concat(data.items);
    state.threads.total = data.total;
    state.threads.done = state.threads.items.length >= data.total;
    renderThreads();
  } catch (error) {
    if (requestId === state.threads.requestId) {
      $('#threads-list').innerHTML = `<div class="empty-state"><p>Не удалось загрузить цепочки: ${esc(error.message)}</p></div>`;
    }
  } finally {
    if (requestId === state.threads.requestId) state.threads.loading = false;
  }
}

/* ---------- digest ---------- */
const MONTHS_NOM = ['январь', 'февраль', 'март', 'апрель', 'май', 'июнь', 'июль', 'август', 'сентябрь', 'октябрь', 'ноябрь', 'декабрь'];
const MONTHS_GEN = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря'];

function pluralRu(n, one, few, many) {
  const value = Math.abs(Number(n) || 0);
  if (value % 10 === 1 && value % 100 !== 11) return one;
  if (value % 10 >= 2 && value % 10 <= 4 && !(value % 100 >= 12 && value % 100 <= 14)) return few;
  return many;
}

function formatDateLongRu(iso) {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso || '');
  if (!match) return formatDateOnly(iso);
  const month = MONTHS_GEN[Number(match[2]) - 1] || match[2];
  return `${Number(match[3])} ${month} ${match[1]}`;
}

function shiftIsoDate(iso, days) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || '');
  if (!match) return '';
  const dt = new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3])));
  dt.setUTCDate(dt.getUTCDate() + Number(days || 0));
  return dt.toISOString().slice(0, 10);
}

function digestSourceClass(source) {
  return ({
    'план': 'plan', 'тема': 'subject', 'письмо': 'body', 'месяц': 'month', 'событие': 'event',
  })[source] || '';
}

function digestDateChips(chips) {
  if (!chips || !chips.length) return '<span class="digest-muted">даты не указаны</span>';
  return chips.map((chip) => `<span class="date-chip ${digestSourceClass(chip.source)}" title="Источник: ${esc(chip.source || '')}">${esc(chip.label || chip.start || '')}</span>`).join('');
}

function digestDateRow(chips, withLabel = true) {
  return `<div class="digest-dates">${withLabel ? '<span class="digest-inline-label">Даты:</span>' : ''}${digestDateChips(chips)}</div>`;
}

function digestFileTile(att) {
  const kind = att.kind || 'other';
  const label = KIND_LABELS[kind] || 'FILE';
  const preview = att.thumb_url
    ? `<span class="digest-file-thumb"><img src="${esc(att.thumb_url)}" loading="lazy" alt=""></span>`
    : `<span class="digest-file-thumb digest-file-icon ${esc(kind)}">${esc(label)}</span>`;
  const url = att.url || '#';
  return `<a class="digest-file" href="${esc(url)}" target="_blank" rel="noopener" title="${esc(att.filename || 'файл')}">
    ${preview}
    <span class="digest-file-body">
      <span class="digest-file-name">${esc(att.filename || 'файл')}</span>
      <span class="digest-file-meta">${esc(att.kind_label || label)} · ${esc(formatBytes(att.size))}</span>
    </span>
  </a>`;
}

function digestFilesBlock(files) {
  if (!files || !files.length) return '';
  return `<div class="digest-subblock">
    <div class="digest-subhead">Макеты и файлы <span class="count">${files.length}</span></div>
    <div class="digest-files">${files.map(digestFileTile).join('')}</div>
  </div>`;
}

function digestLinksBlock(links) {
  if (!links || !links.length) return '';
  return `<div class="digest-subblock">
    <div class="digest-subhead">Материалы по ссылкам <span class="count">${links.length}</span></div>
    <div class="digest-links">${links.map((link) => `<a class="digest-link" href="${esc(safeUrl(link.url))}" target="_blank" rel="noopener noreferrer" title="${esc(link.url)}">
      <span class="digest-link-domain">${esc(link.domain || 'ссылка')}</span>
      ${linkStatusBadge(link.status || 'unchecked')}
    </a>`).join('')}</div>
  </div>`;
}

function digestSignalsBlock(signals) {
  if (!signals || !signals.length) return '';
  return `<div class="digest-subblock">
    <div class="digest-subhead">Сигналы <span class="count">${signals.length}</span></div>
    <div class="signals-list">${renderSignalRows(signals)}</div>
  </div>`;
}

function renderDigestItem(item) {
  const campaign = item.campaign ? `<span class="badge blue">${esc(item.campaign)}</span>` : '';
  const direction = item.is_sent
    ? '<span class="badge sent">отправленное</span>'
    : '<span class="badge incoming">входящее</span>';
  const summary = item.summary ? `<div class="digest-summary">${esc(item.summary)}</div>` : '';
  const preview = item.preview && item.preview !== item.summary
    ? `<div class="digest-preview">${esc(item.preview)}</div>` : '';
  return `<article class="digest-item ${item.is_sent ? 'is-sent' : ''}">
    <div class="digest-item-head">
      <div class="digest-item-title">
        <span class="digest-time">${esc(formatDateTimeShort(item.date_iso) || item.time || '')}</span>
        ${direction}
        <span class="digest-subject" title="${esc(item.subject)}">${esc(item.subject_clean || item.subject)}</span>
      </div>
      <button class="btn btn-sm digest-open-btn" type="button" data-action="open-email" data-id="${item.id}">Открыть письмо</button>
    </div>
    <div class="digest-item-meta">
      <span>${esc(item.from_name || item.from_email || 'без отправителя')}</span>
      ${campaign}
      ${item.analyzed ? '<span class="badge gray" title="Письмо разобрано локальной моделью">LLM</span>' : ''}
    </div>
    ${summary || preview || '<div class="digest-preview digest-muted">Короткое письмо без содержательного текста.</div>'}
    ${digestDateRow(item.date_ranges)}
    ${digestFilesBlock(item.attachments)}
    ${digestLinksBlock(item.links)}
    ${digestSignalsBlock(item.signals)}
  </article>`;
}

function renderDigestGroup(group) {
  const files = group.files || 0;
  const signals = group.signals || 0;
  const campaigns = (group.campaigns || []).map((name) => `<span class="badge blue">${esc(name)}</span>`).join('');
  return `<section class="digest-group">
    <div class="digest-group-head">
      <h3>${esc(group.label || 'Без бренда')}</h3>
      <span class="badge accent">${group.count} ${pluralRu(group.count, 'письмо', 'письма', 'писем')}</span>
      ${files ? `<span class="badge">${files} ${pluralRu(files, 'файл', 'файла', 'файлов')}</span>` : ''}
      ${signals ? `<span class="badge red">${signals} ${pluralRu(signals, 'сигнал', 'сигнала', 'сигналов')}</span>` : ''}
      ${campaigns}
    </div>
    <div class="digest-group-items">${(group.items || []).map(renderDigestItem).join('')}</div>
  </section>`;
}

function renderDigestDaysStrip(data) {
  const strip = $('#digest-days-strip');
  if (!strip) return;
  const days = (data.days || []).slice().reverse();
  const countEl = $('#digest-days-count');
  if (countEl) countEl.textContent = days.length ? String(days.length) : '';
  if (!days.length) {
    strip.innerHTML = '';
    return;
  }
  strip.innerHTML = days.map((day) => {
    const active = day.date === data.date ? ' active' : '';
    return `<button class="digest-day-chip${active}" type="button" data-digest-day="${esc(day.date)}" title="${esc(formatDateOnly(day.date))}: ${day.total} писем, ${day.files} файлов">
      <b>${esc(formatDateOnly(day.date).slice(0, 5))}</b>
      <span>${day.total} писем · ${day.files} файлов</span>
    </button>`;
  }).join('');
}

function updateDigestTabCount(date) {
  const el = $('#tab-digest-count');
  if (!el) return;
  const value = date || state.digest.meta.date_max || '';
  el.textContent = value ? formatDateOnly(value).slice(0, 5) : '';
  el.title = value ? `Последняя выжимка: ${formatDateOnly(value)}` : '';
}

function updateDigestDayControls(data) {
  const dateInput = $('#digest-day-date');
  if (!dateInput) return;
  dateInput.value = data.date || '';
  dateInput.min = data.date_min || '';
  dateInput.max = data.date_max || '';
  const prev = $('#digest-day-prev');
  const next = $('#digest-day-next');
  prev.disabled = !data.prev_date;
  next.disabled = !data.next_date;
  prev.title = data.prev_date ? `Предыдущий день с письмами: ${formatDateOnly(data.prev_date)}` : 'Раньше писем нет';
  next.title = data.next_date ? `Следующий день с письмами: ${formatDateOnly(data.next_date)}` : 'Позже писем нет';
  const range = $('#digest-day-range');
  if (range) {
    range.textContent = `В базе: ${formatDateOnly(data.date_min)} — ${formatDateOnly(data.date_max)} · ${(data.days || []).length} ${pluralRu((data.days || []).length, 'день', 'дня', 'дней')} с письмами`;
  }
  updateDigestTabCount(data.date_max);
}

function renderDigestDay(data) {
  updateDigestDayControls(data);
  renderDigestDaysStrip(data);
  let html = '';

  if (!data.items || !data.items.length) {
    const actions = [];
    if (data.prev_date) actions.push(`<button class="btn btn-sm" type="button" data-digest-day="${esc(data.prev_date)}">← ${esc(formatDateOnly(data.prev_date))}</button>`);
    if (data.next_date) actions.push(`<button class="btn btn-sm" type="button" data-digest-day="${esc(data.next_date)}">${esc(formatDateOnly(data.next_date))} →</button>`);
    html += `<div class="digest-empty">
      <h3>В этот день писем нет</h3>
      <p>Можно перейти к ближайшему дню с письмами.</p>
      ${actions.length ? `<div class="digest-empty-actions">${actions.join('')}</div>` : ''}
    </div>`;
  } else {
    const q = state.digest.q || '';
    const groups = (data.groups || []).map((group) => {
      const items = (group.items || []).filter((item) => matchesTabSearch(item, q));
      return {
        ...group,
        items,
        count: items.length,
        files: items.reduce((sum, item) => sum + (item.attachments || []).length, 0),
        signals: items.reduce((sum, item) => sum + (item.signals || []).length, 0),
        campaigns: [...new Set(items.map((item) => item.campaign).filter(Boolean))],
      };
    }).filter((group) => group.items.length);
    if (q && !groups.length) {
      html += `<div class="digest-empty">
        <h3>Писем по запросу в этот день нет</h3>
        <p>Попробуйте изменить запрос или очистить поле поиска.</p>
      </div>`;
    } else {
      html += `<div class="digest-groups">${groups.map(renderDigestGroup).join('')}</div>`;
    }
  }
  $('#digest-day').innerHTML = html;
}

async function loadDigestMeta() {
  try {
    const data = await api('/api/digest/days');
    state.digest.meta = {
      date_min: data.date_min || '',
      date_max: data.date_max || '',
      total_days: data.total_days || 0,
    };
    const dateInput = $('#digest-day-date');
    if (dateInput) {
      dateInput.min = state.digest.meta.date_min;
      dateInput.max = state.digest.meta.date_max;
    }
    updateDigestTabCount(state.digest.meta.date_max);
  } catch (error) {
    console.error(error);
  }
}

async function loadDigestDay(day = '') {
  const requestId = ++state.digest.day.requestId;
  state.digest.day.loading = true;
  const container = $('#digest-day');
  if (container) container.innerHTML = '<div class="loading-line"><span class="spinner"></span>Загрузка выжимки…</div>';
  try {
    const query = day ? `?date=${encodeURIComponent(day)}` : '';
    const data = await api(`/api/digest/day${query}`);
    if (requestId !== state.digest.day.requestId) return;
    state.digest.day.data = data;
    state.digest.day.date = data.date;
    state.digest.meta.date_min = data.date_min || state.digest.meta.date_min;
    state.digest.meta.date_max = data.date_max || state.digest.meta.date_max;
    renderDigestDay(data);
    scheduleUiStateSave();
  } catch (error) {
    if (requestId === state.digest.day.requestId && container) {
      container.innerHTML = `<div class="notice error">Не удалось загрузить выжимку: ${esc(error.message)} <span class="spacer"></span><button class="btn btn-sm" type="button" id="digest-day-retry">Повторить</button></div>`;
      const retry = $('#digest-day-retry');
      if (retry) retry.addEventListener('click', () => loadDigestDay(day));
    }
  } finally {
    if (requestId === state.digest.day.requestId) state.digest.day.loading = false;
  }
}

function digestBrandOptionLabel(brand) {
  return `${brand.name} · ${brand.count} ${pluralRu(brand.count, 'письмо', 'письма', 'писем')}`;
}

async function loadDigestBrands() {
  if (state.digest.brands.loading) return;
  state.digest.brands.loading = true;
  const select = $('#digest-brand-select');
  if (select) select.innerHTML = '<option value="">Загрузка брендов…</option>';
  try {
    const data = await api('/api/digest/brands');
    state.digest.brands.items = data.items || [];
    state.digest.brands.date_min = data.date_min || '';
    state.digest.brands.date_max = data.date_max || '';
    state.digest.brands.loaded = true;
    if (select) {
      select.innerHTML = '<option value="">Выберите бренд</option>'
        + state.digest.brands.items.map((brand) => `<option value="${esc(brand.name)}">${esc(digestBrandOptionLabel(brand))}</option>`).join('')
        + '<option value="Без бренда">Без бренда (не распознано)</option>';
      const current = state.digest.brand.name;
      if (current) select.value = current;
      if (!select.value && state.digest.brands.items.length) {
        select.value = state.digest.brands.items[0].name;
        state.digest.brand.name = select.value;
      }
    }
    if (!state.digest.brand.name) state.digest.brand.name = select ? select.value : '';
    setDigestPreset(state.digest.brand.preset || 'all');
    if (state.digest.brand.pending) {
      const pending = state.digest.brand.pending;
      state.digest.brand.pending = null;
      if (pending.preset) setDigestPreset(pending.preset);
      if (pending.from) $('#digest-from').value = pending.from;
      if (pending.to) $('#digest-to').value = pending.to;
    }
    if (state.digest.brand.name) await loadDigestBrand();
  } catch (error) {
    if (select) select.innerHTML = `<option value="">Ошибка: ${esc(error.message)}</option>`;
    const container = $('#digest-brand');
    if (container) container.innerHTML = `<div class="notice error">Не удалось загрузить бренды: ${esc(error.message)}</div>`;
  } finally {
    state.digest.brands.loading = false;
  }
}

function setDigestPreset(preset) {
  state.digest.brand.preset = String(preset || 'all');
  $$('#digest-period-presets .seg').forEach((button) => {
    button.classList.toggle('active', button.dataset.days === state.digest.brand.preset);
  });
  const min = state.digest.brands.date_min || state.digest.meta.date_min;
  const max = state.digest.brands.date_max || state.digest.meta.date_max;
  if (!max) return;
  let from = min;
  if (state.digest.brand.preset !== 'all') {
    from = shiftIsoDate(max, -(Number(state.digest.brand.preset) - 1));
    if (min && from && from < min) from = min;
  }
  $('#digest-from').value = from || '';
  $('#digest-to').value = max || '';
}

async function loadDigestBrand() {
  const select = $('#digest-brand-select');
  const brand = (select && select.value) || state.digest.brand.name;
  if (!brand) {
    toast('Выберите бренд', 'error');
    return;
  }
  state.digest.brand.name = brand;
  const from = $('#digest-from').value;
  const to = $('#digest-to').value;
  if (from && to && from > to) {
    toast('Дата начала периода больше даты окончания', 'error');
    return;
  }
  const requestId = ++state.digest.brand.requestId;
  state.digest.brand.loading = true;
  const container = $('#digest-brand');
  if (container) {
    container.hidden = false;
    container.innerHTML = '<div class="loading-line"><span class="spinner"></span>Собираю историю по бренду…</div>';
  }
  try {
    const params = new URLSearchParams({ brand });
    if (from) params.set('from', from);
    if (to) params.set('to', to);
    const data = await api(`/api/digest/brand?${params.toString()}`);
    if (requestId !== state.digest.brand.requestId) return;
    state.digest.brand.data = data;
    state.digest.brand.limit = 30;
    state.digest.brand.name = data.brand || brand;
    if (select) select.value = data.brand || 'Без бренда';
    $('#digest-from').value = data.from || '';
    $('#digest-to').value = data.to || '';
    renderDigestBrand(data);
    scheduleUiStateSave();
  } catch (error) {
    if (requestId === state.digest.brand.requestId && container) {
      container.innerHTML = `<div class="notice error">Не удалось собрать историю: ${esc(error.message)}</div>`;
    }
  } finally {
    if (requestId === state.digest.brand.requestId) state.digest.brand.loading = false;
  }
}

function renderDigestTimelineItem(item) {
  const files = item.attachments || [];
  const links = item.links || [];
  const badges = [
    item.is_sent ? '<span class="badge sent">отправленное</span>' : '<span class="badge incoming">входящее</span>',
  ];
  if (item.campaign) badges.push(`<span class="badge blue">${esc(item.campaign)}</span>`);
  badges.push(...(item.signals || []).map((signal) => signalBadge(signal.type)));
  if (files.length) badges.push(`<span class="badge">${files.length} ${pluralRu(files.length, 'файл', 'файла', 'файлов')}</span>`);
  if (links.length) badges.push(`<span class="badge">${links.length} ${pluralRu(links.length, 'ссылка', 'ссылки', 'ссылок')}</span>`);
  const text = item.summary || item.preview || '';
  return `<div class="digest-timeline-item">
    <div class="digest-timeline-when">
      <b>${esc(formatDateTimeShort(item.date_iso) || formatDateOnly(item.day))}</b>
    </div>
    <div class="digest-timeline-body">
      <div class="digest-timeline-subject" title="${esc(item.subject)}">${esc(item.subject_clean || item.subject)}</div>
      <div class="digest-timeline-meta">${badges.join('')}</div>
      ${text ? `<div class="digest-timeline-text">${esc(text)}</div>` : ''}
      ${item.date_ranges && item.date_ranges.length ? `<div class="digest-chip-row">${digestDateChips(item.date_ranges)}</div>` : ''}
      <button class="btn btn-sm btn-ghost digest-open-btn" type="button" data-action="open-email" data-id="${item.id}">Открыть письмо</button>
    </div>
  </div>`;
}

function renderDigestCampaigns(campaigns) {
  if (!campaigns || !campaigns.length) return '<p class="hint">Кампании в темах писем не выделены.</p>';
  return campaigns.map((campaign) => `<div class="digest-campaign">
    <div class="digest-campaign-main">
      <div class="digest-campaign-name">${esc(campaign.name)}</div>
      <div class="digest-campaign-period">${esc(campaign.period_text || '')}</div>
    </div>
    <div class="digest-campaign-meta">
      <span class="badge accent">${campaign.count} ${pluralRu(campaign.count, 'письмо', 'письма', 'писем')}</span>
      ${campaign.file_count ? `<span class="badge blue">${campaign.file_count} ${pluralRu(campaign.file_count, 'файл', 'файла', 'файлов')}</span>` : ''}
      ${campaign.signals ? `<span class="badge red">${campaign.signals} ${pluralRu(campaign.signals, 'сигнал', 'сигнала', 'сигналов')}</span>` : ''}
    </div>
    ${campaign.dates && campaign.dates.length ? `<div class="digest-chip-row">${campaign.dates.map((label) => `<span class="date-chip">${esc(label)}</span>`).join('')}</div>` : ''}
  </div>`).join('');
}

function renderDigestLayouts(layouts) {
  if (!layouts || !layouts.length) return '<p class="hint">Файлов-макетов за период не было.</p>';
  return `<div class="digest-layout-grid">${layouts.map((layout) => {
    const label = KIND_LABELS[layout.kind] || 'FILE';
    const preview = layout.thumb_url
      ? `<img src="${esc(layout.thumb_url)}" loading="lazy" alt="">`
      : `<span class="attachment-icon ${esc(layout.kind || 'other')}">${esc(label)}</span>`;
    const previewBlock = layout.url
      ? `<a class="digest-layout-preview" href="${esc(layout.url)}" target="_blank" rel="noopener">${preview}</a>`
      : `<div class="digest-layout-preview">${preview}</div>`;
    const open = layout.url
      ? `<a class="btn btn-sm" href="${esc(layout.url)}" target="_blank" rel="noopener">Открыть</a>` : '';
    const email = layout.email_ids && layout.email_ids.length
      ? `<button class="btn btn-sm btn-ghost" type="button" data-action="open-email" data-id="${layout.email_ids[0]}">Письмо</button>` : '';
    return `<div class="digest-layout">
      ${previewBlock}
      <div class="digest-layout-body">
        <div class="digest-layout-name" title="${esc(layout.filename)}">${esc(layout.filename)}</div>
        <div class="digest-layout-meta">${esc(layout.kind_label || label)} · ×${layout.count} · ${layout.email_count} ${pluralRu(layout.email_count, 'письмо', 'письма', 'писем')}</div>
        ${layout.date_chips && layout.date_chips.length ? `<div class="digest-chip-row">${layout.date_chips.map((item) => `<span class="date-chip">${esc(item)}</span>`).join('')}</div>` : ''}
        ${layout.campaigns && layout.campaigns.length ? `<div class="digest-chip-row">${layout.campaigns.map((item) => `<span class="badge blue">${esc(item)}</span>`).join('')}</div>` : ''}
        <div class="digest-layout-actions">${open}${email}</div>
      </div>
    </div>`;
  }).join('')}</div>`;
}

function renderDigestMonths(months) {
  if (!months || !months.length) return '<p class="hint">Нет данных по месяцам.</p>';
  const max = Math.max(...months.map((month) => month.emails || 0), 1);
  return months.map((month) => {
    const [year, monthNumber] = (month.month || '').split('-');
    const label = `${MONTHS_NOM[Number(monthNumber) - 1] || monthNumber} ${year || ''}`.trim();
    const width = Math.max(4, Math.round((month.emails || 0) / max * 100));
    return `<div class="digest-month-row">
      <span class="digest-month-label">${esc(label)}</span>
      <span class="digest-month-bar"><span style="width:${width}%"></span></span>
      <span class="digest-month-meta">${month.emails} писем · ${month.files} файлов</span>
    </div>`;
  }).join('');
}

function renderDigestSignalGroups(signals) {
  if (!signals || !signals.length) {
    return '<p class="hint">Сигналов «нет макета / не прислали / вопросы запуска» за период не найдено.</p>';
  }
  return signals.map((signal) => {
    const [, color] = SIGNAL_TYPES[signal.type] || SIGNAL_TYPES.other;
    const quotes = (signal.quotes || []).map((quote) => `<div class="digest-signal-quote">
      ${quote.quote ? `<div class="signal-quote">${esc(quote.quote)}</div>` : ''}
      ${quote.comment ? `<div class="signal-comment">${esc(quote.comment)}</div>` : ''}
      <div class="digest-signal-quote-meta">
        <span>${esc(formatDateOnly(quote.date))} · ${esc(quote.subject || '')}</span>
        <button class="btn btn-sm btn-ghost" type="button" data-action="open-email" data-id="${quote.email_id}">Открыть</button>
      </div>
    </div>`).join('');
    return `<div class="digest-signal-group">
      <div class="digest-signal-head">
        <span class="badge ${color} signal-badge">⚑ ${esc(signal.label)}</span>
        <span class="digest-signal-count">${signal.count}</span>
      </div>
      ${quotes || '<p class="hint">Без цитаты.</p>'}
    </div>`;
  }).join('');
}

function renderDigestBrand(data) {
  const stats = data.stats || {};
  const q = state.digest.q || '';
  const view = q ? {
    ...data,
    campaigns: (data.campaigns || []).filter((item) => matchesTabSearch(item, q)),
    layouts: (data.layouts || []).filter((item) => matchesTabSearch(item, q)),
    signals: (data.signals || [])
      .map((group) => ({
        ...group,
        quotes: (group.quotes || []).filter((item) => matchesTabSearch(item, q)),
      }))
      .filter((group) => group.quotes.length),
    timeline: (data.timeline || []).filter((item) => matchesTabSearch(item, q)),
  } : data;
  const brandLabel = data.brand_label || data.brand || 'Без бренда';
  const tiles = [
    ['Писем', stats.emails], ['Входящих', stats.incoming], ['Наших', stats.sent],
    ['Активных дней', stats.active_days], ['Цепочек', stats.threads],
    ['Файлов', stats.files], ['Уникальных макетов', stats.unique_files],
    ['Креативов', stats.creatives], ['Ссылок', stats.links],
    ['Кампаний', stats.campaigns], ['Сигналов', stats.signals],
  ];
  const narrative = (data.narrative || []).map((item) => `<li>${esc(item)}</li>`).join('');
  const timeline = view.timeline || [];
  const limit = state.digest.brand.limit || 30;
  const shown = timeline.slice(0, limit);
  let html = `<div class="digest-hero digest-brand-hero">
    <div class="digest-hero-head">
      <div>
        <div class="digest-hero-date">${esc(brandLabel)}</div>
        <div class="digest-hero-sub">${esc(data.period_label || '')} · краткая история по бренду</div>
      </div>
      <div class="digest-hero-badges">
        <span class="badge accent">${stats.emails || 0} ${pluralRu(stats.emails, 'письмо', 'письма', 'писем')}</span>
        ${stats.files ? `<span class="badge blue">${stats.files} ${pluralRu(stats.files, 'файл', 'файла', 'файлов')}</span>` : ''}
        ${stats.signals ? `<span class="badge red">${stats.signals} ${pluralRu(stats.signals, 'сигнал', 'сигнала', 'сигналов')}</span>` : ''}
      </div>
    </div>
    <div class="digest-stats">${tiles.map(([label, value]) => `<div class="digest-stat"><b>${Number(value || 0)}</b><span>${esc(label)}</span></div>`).join('')}</div>
    ${narrative ? `<div class="digest-narrative"><h3>Кратко</h3><ul>${narrative}</ul></div>` : ''}
  </div>`;

  html += `<div class="digest-two-col">
    <section class="digest-block">
      <h3 class="digest-block-title">Кампании <span class="count">${(view.campaigns || []).length}</span></h3>
      ${renderDigestCampaigns(view.campaigns)}
    </section>
    <section class="digest-block">
      <h3 class="digest-block-title">По месяцам</h3>
      ${renderDigestMonths(data.months)}
    </section>
  </div>`;

  html += `<section class="digest-block">
    <h3 class="digest-block-title">Макеты и файлы <span class="count">${(view.layouts || []).length}</span></h3>
    ${renderDigestLayouts(view.layouts)}
  </section>`;

  html += `<section class="digest-block">
    <h3 class="digest-block-title">Сигналы <span class="count">${q ? (view.signals || []).reduce((sum, group) => sum + (group.quotes || []).length, 0) : (stats.signals || 0)}</span></h3>
    ${renderDigestSignalGroups(view.signals)}
  </section>`;

  html += `<section class="digest-block">
    <h3 class="digest-block-title">Хронология <span class="count">${timeline.length}</span></h3>
    ${shown.length ? `<div class="digest-timeline">${shown.map(renderDigestTimelineItem).join('')}</div>` : `<p class="hint">${q ? 'Писем по запросу за выбранный период нет.' : 'Писем за выбранный период нет.'}</p>`}
    ${timeline.length > limit ? `<button class="btn btn-load" type="button" data-action="digest-more">Показать ещё ${Math.min(30, timeline.length - limit)}</button>` : ''}
  </section>`;

  $('#digest-brand').innerHTML = html;
}

function switchDigestMode(mode) {
  state.digest.mode = mode === 'brand' ? 'brand' : 'day';
  $$('#digest-mode .seg').forEach((button) => {
    button.classList.toggle('active', button.dataset.mode === state.digest.mode);
  });
  const isDay = state.digest.mode === 'day';
  $('#digest-day-controls').hidden = !isDay;
  $('#digest-brand-controls').hidden = isDay;
  if (!isDay) closeDaysDropdown();
  $('#digest-day').hidden = !isDay;
  $('#digest-brand').hidden = isDay;
  if (isDay) {
    if (!state.digest.day.data) loadDigestDay(state.digest.day.date || state.digest.meta.date_max || '');
  } else if (!state.digest.brands.loaded) {
    loadDigestBrands();
  } else if (!state.digest.brand.data) {
    loadDigestBrand();
  }
}

/* ---------- news & senders ---------- */
function setPeriodPreset(prefix, days) {
  const metaMax = state.digest.meta.date_max || state.digest.brands.date_max || '';
  const metaMin = state.digest.meta.date_min || state.digest.brands.date_min || '';
  const fromEl = $(`#${prefix}-from`);
  const toEl = $(`#${prefix}-to`);
  if (!fromEl || !toEl || !metaMax) return;
  let from = metaMin;
  if (days !== 'all') {
    from = shiftIsoDate(metaMax, -(Number(days) - 1));
    if (metaMin && from && from < metaMin) from = metaMin;
  }
  fromEl.value = from || '';
  toEl.value = metaMax || '';
}

const NEWS_KIND_COLORS = { layout: 'blue', signal: 'red', dates: 'purple' };

function renderNewsItem(item) {
  const color = NEWS_KIND_COLORS[item.kind] || 'gray';
  const badges = [`<span class="badge ${color}">${esc(item.kind_label || item.kind)}</span>`];
  if (item.brand) badges.push(`<span class="badge purple">${esc(item.brand)}</span>`);
  if (item.campaign) badges.push(`<span class="badge blue">${esc(item.campaign)}</span>`);
  const seenSignalTypes = new Set();
  badges.push(...(item.signals || [])
    .filter((signal) => {
      if (seenSignalTypes.has(signal.type)) return false;
      seenSignalTypes.add(signal.type);
      return true;
    })
    .map((signal) => signalBadge(signal.type)));
  if (item.is_sent) badges.push('<span class="badge sent">отправленное</span>');
  const files = (item.files || []).length
    ? `<div class="news-files">${item.files.map((file) => `<span class="news-file" title="${esc(file.filename)}">${esc(KIND_LABELS[file.kind] || 'FILE')} · ${esc(file.filename)}</span>`).join('')}</div>`
    : '';
  const dates = item.date_labels
    ? `<div class="news-dates"><span class="digest-inline-label">Даты:</span><span class="date-chip subject">${esc(item.date_labels)}</span></div>`
    : '';
  return `<article class="news-item kind-${esc(item.kind || '')}">
    <div class="news-when">
      <b>${esc(formatDateTimeShort(item.date_iso) || formatDateOnly(item.day))}</b>
    </div>
    <div class="news-body">
      <div class="news-headline">${esc(item.headline)}</div>
      <div class="news-badges">${badges.join('')}</div>
      ${item.text ? `<div class="news-text">${esc(item.text)}</div>` : ''}
      ${dates}
      ${files}
      <div class="news-meta">
        <span title="${esc(item.subject)}">${esc(item.subject || '')}</span>
        <button class="btn btn-sm btn-ghost" type="button" data-action="open-email" data-id="${item.email_id}">Открыть письмо</button>
      </div>
    </div>
  </article>`;
}

function renderNews() {
  const list = $('#news-list');
  const countEl = $('#tab-news-count');
  if (!list) return;
  if (countEl) countEl.textContent = state.news.total ? String(state.news.total) : '';
  const rangeEl = $('#news-range');
  const data = state.news.data;
  const q = state.news.q || '';
  const filtered = q
    ? state.news.items.filter((item) => matchesTabSearch(item, q))
    : state.news.items;
  if (rangeEl && data) {
    const stats = data.stats || {};
    rangeEl.textContent = `За период ${formatDateOnly(data.from)} — ${formatDateOnly(data.to)} · событий: ${data.total}`
      + ` (макетов/файлов: ${stats.layouts || 0}, сигналов: ${stats.signals || 0})`
      + (q ? ` · по запросу: ${filtered.length}` : '');
  }
  if (!filtered.length) {
    list.innerHTML = q
      ? `<div class="digest-empty"><h3>Новостей по запросу не найдено</h3><p>Попробуйте изменить запрос или очистить поле поиска.</p></div>`
      : `<div class="digest-empty"><h3>Новостей за период нет</h3><p>Попробуйте расширить период или выберите «Всё время».</p></div>`;
    return;
  }
  const sorted = filtered.slice().sort((a, b) => {
    const cmp = String(a.date_iso || '').localeCompare(String(b.date_iso || ''))
      || (Number(a.email_id) - Number(b.email_id));
    return state.news.sort === 'old' ? cmp : -cmp;
  });
  const shown = sorted.slice(0, state.news.limit || 50);
  let html = `<div class="news-feed">${shown.map(renderNewsItem).join('')}</div>`;
  if (sorted.length > shown.length) {
    const rest = Math.min(50, sorted.length - shown.length);
    html += `<button class="btn btn-load" type="button" data-action="news-more">Показать ещё ${rest}</button>`;
  }
  list.innerHTML = html;
}

async function loadNews() {
  if (state.news.loading) return;
  const fromEl = $('#news-from');
  const toEl = $('#news-to');
  if (fromEl && toEl && !fromEl.value && !toEl.value) setPeriodPreset('news', 'all');
  state.news.loading = true;
  state.news.requestId += 1;
  const requestId = state.news.requestId;
  const list = $('#news-list');
  if (list) list.innerHTML = '<div class="loading-line"><span class="spinner"></span>Собираю новости…</div>';
  try {
    const params = new URLSearchParams({ limit: '500' });
    if (fromEl && fromEl.value) params.set('from', fromEl.value);
    if (toEl && toEl.value) params.set('to', toEl.value);
    const data = await api(`/api/digest/news?${params.toString()}`);
    if (requestId !== state.news.requestId) return;
    state.news.data = data;
    state.news.items = data.items || [];
    state.news.total = data.total || 0;
    state.news.limit = 50;
    state.news.loaded = true;
    if (fromEl) fromEl.value = data.from || fromEl.value;
    if (toEl) toEl.value = data.to || toEl.value;
    renderNews();
    scheduleUiStateSave();
  } catch (error) {
    if (requestId === state.news.requestId && list) {
      list.innerHTML = `<div class="notice error">Не удалось загрузить новости: ${esc(error.message)}</div>`;
    }
  } finally {
    state.news.loading = false;
  }
}

function senderDomainNames() {
  return ((state.senders.data && state.senders.data.domains) || []).map((domain) => domain.domain);
}

function selectedSenderDomains() {
  const all = senderDomainNames();
  if (!Array.isArray(state.senders.domains)) return all;
  return state.senders.domains.filter((domain) => all.includes(domain));
}

function renderSenderDomainFilter() {
  const el = $('#senders-domain-filter');
  if (!el) return;
  const domains = (state.senders.data && state.senders.data.domains) || [];
  if (!domains.length) {
    el.innerHTML = '';
    return;
  }
  const selected = new Set(selectedSenderDomains());
  const allSelected = domains.every((domain) => selected.has(domain.domain));
  el.innerHTML = `<label class="domain-all"><input type="checkbox" data-domain-all ${allSelected ? 'checked' : ''}> Все домены</label>`
    + domains.map((domain) => `<label><input type="checkbox" data-domain="${esc(domain.domain)}" ${selected.has(domain.domain) ? 'checked' : ''}> ${esc(domain.domain)} <span class="domain-count">${domain.emails}</span></label>`).join('');
}

function renderSenders() {
  const list = $('#senders-list');
  const summary = $('#senders-summary');
  const countEl = $('#tab-senders-count');
  if (!list) return;
  const data = state.senders.data;
  if (countEl) countEl.textContent = state.senders.items.length ? String(state.senders.items.length) : '';
  if (summary) {
    if (data && data.stats) {
      const s = data.stats;
      summary.innerHTML = `<span><b>${s.emails}</b> писем</span>`
        + `<span>${s.incoming} входящих</span><span>${s.sent} наших</span>`
        + `<span><b>${s.relevant}</b> релевантных</span>`
        + `<span>${s.files} файлов</span><span>${s.links} ссылок</span>`
        + `<span>${s.signals} сигналов</span><span>${s.senders} адресов</span>`;
    } else {
      summary.innerHTML = '';
    }
  }
  renderSenderDomainFilter();
  const q = (state.senders.q || '').toLowerCase();
  const allowed = new Set(selectedSenderDomains());
  const items = state.senders.items.filter((item) => allowed.has(item.domain || 'без домена') && (!q
    || item.email.toLowerCase().includes(q)
    || (item.name || '').toLowerCase().includes(q)
    || (item.domain || '').toLowerCase().includes(q)));
  if (!items.length) {
    list.innerHTML = `<div class="digest-empty"><h3>Адресов не найдено</h3><p>Попробуйте другой запрос или период.</p></div>`;
    return;
  }
  const rows = items.map((item) => {
    const pct = item.total ? Math.round(item.relevant / item.total * 100) : 0;
    const activity = item.first_date === item.last_date
      ? formatDateOnly(item.first_date)
      : `${formatDateOnly(item.first_date)} — ${formatDateOnly(item.last_date)}`;
    return `<tr>
      <td class="sender-addr">
        ${item.name ? `<div class="sender-name">${esc(item.name)}</div>` : ''}
        <div class="sender-email">${esc(item.email)}</div>
      </td>
      <td><span class="badge gray">${esc(item.domain || '—')}</span></td>
      <td class="num"><b>${item.total}</b></td>
      <td class="num">${item.incoming}</td>
      <td class="num">${item.sent}</td>
      <td class="num" title="Релевантных (albion.su / рекламные / связанные с входящими): ${pct}%">${item.relevant}</td>
      <td class="num">${item.files}</td>
      <td class="num">${item.signals ? `<span class="badge red">${item.signals}</span>` : '0'}</td>
      <td class="sender-activity">${esc(activity)}</td>
      <td><button class="btn btn-sm btn-ghost" type="button" data-action="sender-filter" data-email="${esc(item.email)}">Письма</button></td>
    </tr>`;
  }).join('');
  list.innerHTML = `<div class="senders-table-wrap"><table class="senders-table">
    <thead><tr><th>Адрес</th><th>Домен</th><th>Всего</th><th>Входящих</th><th>Наших</th><th>Релевант.</th><th>Файлов</th><th>Сигналов</th><th>Активность</th><th></th></tr></thead>
    <tbody>${rows}</tbody></table></div>`;
}

async function loadSenders() {
  if (state.senders.loading) return;
  const fromEl = $('#senders-from');
  const toEl = $('#senders-to');
  if (fromEl && toEl && !fromEl.value && !toEl.value) setPeriodPreset('senders', 'all');
  state.senders.loading = true;
  state.senders.requestId += 1;
  const requestId = state.senders.requestId;
  const list = $('#senders-list');
  if (list) list.innerHTML = '<div class="loading-line"><span class="spinner"></span>Загрузка адресов…</div>';
  try {
    const params = new URLSearchParams();
    if (fromEl && fromEl.value) params.set('from', fromEl.value);
    if (toEl && toEl.value) params.set('to', toEl.value);
    const query = params.toString();
    const data = await api(`/api/digest/senders${query ? `?${query}` : ''}`);
    if (requestId !== state.senders.requestId) return;
    state.senders.data = data;
    state.senders.items = data.items || [];
    state.senders.loaded = true;
    if (fromEl) fromEl.value = data.from || fromEl.value;
    if (toEl) toEl.value = data.to || toEl.value;
    renderSenders();
    scheduleUiStateSave();
  } catch (error) {
    if (requestId === state.senders.requestId && list) {
      list.innerHTML = `<div class="notice error">Не удалось загрузить адреса: ${esc(error.message)}</div>`;
    }
  } finally {
    state.senders.loading = false;
  }
}

/* ---------- состояние интерфейса на сервере ---------- */
const uiState = { loaded: false, saveTimer: null };

function uiValue(selector) {
  const el = $(selector);
  return el ? el.value : '';
}

function collectUiState() {
  return {
    view: state.view,
    filters: { ...state.filters, from_email: '' },
    digest: {
      mode: state.digest.mode,
      q: state.digest.q || '',
      day: state.digest.day.date || '',
      brand: state.digest.brand.name || '',
      preset: state.digest.brand.preset || 'all',
      from: uiValue('#digest-from'),
      to: uiValue('#digest-to'),
    },
    news: { from: uiValue('#news-from'), to: uiValue('#news-to'), sort: state.news.sort, q: state.news.q || '' },
    senders: {
      from: uiValue('#senders-from'),
      to: uiValue('#senders-to'),
      q: state.senders.q,
      domains: Array.isArray(state.senders.domains) ? state.senders.domains : null,
    },
    reminders: { days: state.reminders.days, q: state.reminders.q || '' },
    threads: { q: state.threads.q },
    archive: { ...state.archive.filters, q: state.archive.q || '' },
  };
}

function scheduleUiStateSave() {
  if (!uiState.loaded) return;
  clearTimeout(uiState.saveTimer);
  uiState.saveTimer = setTimeout(() => {
    api('/api/ui-state', { method: 'PUT', body: { state: collectUiState() } })
      .catch((error) => console.warn('Не удалось сохранить состояние:', error));
  }, 700);
}

function applySavedUiState(saved) {
  if (!saved || typeof saved !== 'object') return;
  if (saved.filters && typeof saved.filters === 'object') {
    Object.assign(state.filters, saved.filters);
    const setValue = (selector, value) => { const el = $(selector); if (el) el.value = value || ''; };
    const setChecked = (selector, value) => { const el = $(selector); if (el) el.checked = Boolean(value); };
    setValue('#search', state.filters.q);
    setValue('#filter-date-from', state.filters.date_from);
    setValue('#filter-date-to', state.filters.date_to);
    setValue('#filter-signal', state.filters.signal_type);
    setChecked('#filter-sent', state.filters.is_sent);
    setChecked('#filter-attachments', state.filters.has_attachments);
    setChecked('#filter-links', state.filters.has_links);
  }
  const digest = saved.digest || {};
  if (digest.mode) state.digest.mode = digest.mode === 'brand' ? 'brand' : 'day';
  if (digest.q) state.digest.q = digest.q;
  if (digest.day) state.digest.day.date = digest.day;
  if (digest.brand) state.digest.brand.name = digest.brand;
  state.digest.brand.pending = {
    preset: digest.preset || 'all',
    from: digest.from || '',
    to: digest.to || '',
  };
  const news = saved.news || {};
  if (news.from) $('#news-from').value = news.from;
  if (news.to) $('#news-to').value = news.to;
  if (news.sort === 'old' || news.sort === 'new') state.news.sort = news.sort;
  if (news.q) state.news.q = news.q;
  const sortEl = $('#news-sort');
  if (sortEl) sortEl.value = state.news.sort;
  const senders = saved.senders || {};
  if (senders.from) $('#senders-from').value = senders.from;
  if (senders.to) $('#senders-to').value = senders.to;
  if (senders.q) {
    state.senders.q = senders.q;
  }
  if (Array.isArray(senders.domains)) state.senders.domains = senders.domains;
  const reminders = saved.reminders || {};
  if (reminders.q) state.reminders.q = reminders.q;
  if (reminders.days) {
    state.reminders.days = Number(reminders.days) || 30;
    $$('#reminder-range .seg').forEach((button) => {
      button.classList.toggle('active', Number(button.dataset.days) === state.reminders.days);
    });
  }
  const threads = saved.threads || {};
  if (threads.q) {
    state.threads.q = threads.q;
  }
  const archive = saved.archive || {};
  if (archive && typeof archive === 'object') {
    if (typeof archive.class === 'string') state.archive.filters.class = archive.class;
    state.archive.filters.onlyErrors = Boolean(archive.onlyErrors);
    state.archive.filters.hideEmpty = archive.hideEmpty !== false;
    if (typeof archive.q === 'string') state.archive.q = archive.q;
    const cls = $('#archive-filter-class');
    if (cls) cls.value = state.archive.filters.class;
    const onlyErrors = $('#archive-filter-errors');
    if (onlyErrors) onlyErrors.checked = state.archive.filters.onlyErrors;
    const hideEmpty = $('#archive-filter-empty');
    if (hideEmpty) hideEmpty.checked = state.archive.filters.hideEmpty;
  }
}

/* ---------- закладка «Архив»: полная загрузка почты на диск ---------- */
const ARCHIVE_CLASS_LABELS = {
  inbox: 'входящие', 'inbox-sub': 'входящие/подпапки', sent: 'отправленные',
  screens: 'экраны', spam: 'спам', trash: 'корзина', drafts: 'черновики',
  other: 'прочее',
};

function fmtBytes(value) {
  const size = Number(value || 0);
  if (!size) return '0';
  const units = ['Б', 'КБ', 'МБ', 'ГБ', 'ТБ'];
  let index = 0;
  let v = size;
  while (v >= 1024 && index < units.length - 1) { v /= 1024; index += 1; }
  return `${v.toFixed(index === 0 || v >= 10 ? 0 : 1)} ${units[index]}`;
}

async function loadArchive() {
  try {
    const data = await api('/api/archive/status');
    applyArchiveStatus(data);
  } catch (error) {
    const box = $('#archive-status');
    if (box) {
      box.innerHTML = `<div class="empty-state"><div class="empty-icon">⚠</div>`
        + `<h2>Архив недоступен</h2><p>${error.message || error}</p></div>`;
    }
  }
}

function updateArchiveCount(status) {
  const badge = $('#tab-archive-count');
  if (!badge) return;
  const stats = (status && status.stats) || {};
  badge.textContent = status && status.running
    ? status.processed || ''
    : (stats.messages || '');
}

function applyArchiveStatus(status) {
  state.archive.status = status;
  state.archive.loaded = true;
  updateArchiveCount(status);
  if (state.view === 'archive') renderArchive(status);
}

function renderArchive(status) {
  const box = $('#archive-status');
  if (!box) return;
  const stats = status.stats || {};
  const content = status.content || {};
  const filters = state.archive.filters;
  const allFolders = status.folders || [];
  const folders = allFolders.filter((folder) => {
    if (filters.class && folder.folder_class !== filters.class) return false;
    if (filters.onlyErrors && folder.status !== 'error') return false;
    if (filters.hideEmpty && !Number(folder.total_uids)) return false;
    return true;
  });
  const total = Number(stats.total_uids || 0);
  const done = Number(stats.downloaded_uids || 0);
  const percent = total ? Math.min(100, Math.round((done / total) * 100)) : (status.done ? 100 : 0);
  const textsDone = (content.text || 0) + (content.full || 0);

  $('#archive-start').hidden = Boolean(status.running);
  $('#archive-stop').hidden = !status.running;
  const backfillBtn = $('#archive-backfill');
  if (backfillBtn) {
    const pendingFull = Number(content.text || 0);
    backfillBtn.hidden = Boolean(status.running) || !pendingFull;
    backfillBtn.textContent = `Докачать вложения (${pendingFull})`;
  }

  const phaseLabel = {
    idle: 'остановлено', scan: 'сканирование папок', headers: 'заголовки',
    text: 'тексты', backfill: 'докачка вложений', sync: 'загрузка',
    done: 'готово', error: 'ошибка',
  }[status.phase] || status.phase;

  const chips = [
    ['Писем в базе', stats.messages || 0],
    ['С текстом', `${textsDone} из ${stats.messages || 0}`],
    ['Вложений', `${stats.attachments || 0} · ${fmtBytes(stats.attachment_bytes)}`],
    ['Папок', `${stats.folders_done || 0}/${stats.folders || 0}`],
    ['Период', stats.first_date
      ? `${String(stats.first_date).slice(0, 10)} — ${String(stats.last_date || '').slice(0, 10)}`
      : '—'],
    ['Ошибок', status.errors || 0],
  ];

  const rows = folders.map((folder) => {
    const fTotal = Number(folder.total_uids || 0);
    const fDone = Number(folder.downloaded || 0);
    const fPercent = fTotal ? Math.min(100, Math.round((fDone / fTotal) * 100))
      : (folder.status === 'done' ? 100 : 0);
    const statusLabel = folder.status === 'done' ? '✓ готово'
      : folder.status === 'error' ? '⚠ ошибка'
        : status.running ? '… качается' : 'в очереди';
    const title = folder.error
      ? `title="${String(folder.error).replace(/"/g, '&quot;')}"` : '';
    const selected = state.archive.folder === folder.name ? ' selected' : '';
    const breakdown = [folder.n_headers ? `з:${folder.n_headers}` : '',
      folder.n_text ? `т:${folder.n_text}` : '',
      folder.n_full ? `п:${folder.n_full}` : ''].filter(Boolean).join(' ');
    return `<div class="archive-folder ${folder.status}${selected}" data-folder="${folder.name.replace(/"/g, '&quot;')}" ${title}>
      <span class="archive-folder-name">${folder.name}</span>
      <span class="archive-folder-class">${ARCHIVE_CLASS_LABELS[folder.folder_class] || folder.folder_class}</span>
      <span class="archive-bar"><span class="archive-bar-fill" style="width:${fPercent}%"></span></span>
      <span class="archive-folder-count">${fDone}/${fTotal}<br><small>${breakdown}</small></span>
      <span class="archive-folder-status">${statusLabel}</span>
    </div>`;
  }).join('');

  box.innerHTML = `
    <div class="archive-summary">
      <div class="archive-progress">
        <div class="archive-bar big"><span class="archive-bar-fill" style="width:${percent}%"></span></div>
        <div class="archive-progress-text">
          <strong>${percent}%</strong> · ${done} из ${total} писем по папкам
          ${status.running ? '<span class="archive-live">● live</span>' : ''}
        </div>
      </div>
      <div class="archive-chips">
        ${chips.map(([label, value]) => `<span class="archive-chip"><b>${value}</b>${label}</span>`).join('')}
      </div>
      <div class="archive-message">
        <span class="archive-phase">${phaseLabel}</span>
        ${status.message || ''}
        ${status.error ? `<span class="archive-error">${status.error}</span>` : ''}
      </div>
      <div class="archive-root">Куда: <code>${status.root || '—'}</code></div>
    </div>
    ${renderArchiveAnalysis()}
    <div class="archive-folders">
      ${rows || `<div class="loading-line">${allFolders.length ? 'Все папки скрыты фильтром' : 'Папки ещё не просканированы'}</div>`}
    </div>
    ${renderArchivePreview()}`;
}

const ARCHIVE_CONTENT_LABELS = { headers: 'заголовки', text: 'текст', full: 'полное', missing: 'нет на сервере' };

function renderArchivePreview() {
  if (!state.archive.messages) {
    return `<div class="archive-preview"><div class="loading-line">Загрузка писем…</div></div>`;
  }
  const items = state.archive.messages;
  const folder = state.archive.folder;
  const head = `<div class="archive-preview-head">
    <h3>Последние письма${folder ? ` · ${folder}` : ''} <span class="count">${items.length}</span></h3>
    ${folder ? '<button class="btn btn-ghost btn-sm" id="archive-preview-reset" type="button">Все папки</button>' : ''}
  </div>`;
  if (!items.length) {
    return `<div class="archive-preview">${head}<div class="loading-line">Пока ничего не скачано</div></div>`;
  }
  const rows = items.map((item) => `
    <div class="archive-msg" data-id="${item.id}" title="${(item.raw_path || '').replace(/"/g, '&quot;')}">
      <span class="archive-msg-date">${String(item.date_iso || '').slice(0, 16).replace('T', ' ')}</span>
      <span class="archive-msg-from">${item.from_name || item.from_email || ''}</span>
      <span class="archive-msg-subject">${item.subject || '(без темы)'}</span>
      <span class="archive-msg-snippet">${item.snippet || ''}</span>
      <span class="archive-msg-state ${item.content_state}">${ARCHIVE_CONTENT_LABELS[item.content_state] || item.content_state}</span>
      <span class="archive-msg-size">${fmtBytes(item.size_bytes)}</span>
    </div>`).join('');
  return `<div class="archive-preview">${head}<div class="archive-preview-list">${rows}</div></div>`;
}

async function openArchiveMessage(id) {
  const box = $('#archive-detail');
  if (!box) return;
  box.hidden = false;
  box.innerHTML = '<div class="loading-line"><span class="spinner"></span>Загружаю письмо…</div>';
  try {
    const data = await api(`/api/archive/message/${id}`);
    state.archive.detail = data;
    renderArchiveDetail(data);
  } catch (error) {
    box.innerHTML = `<div class="empty-state"><div class="empty-icon">⚠</div>
      <h2>Письмо не открылось</h2><p>${error.message || error}</p></div>
      <button class="btn btn-sm archive-detail-close" type="button">Закрыть</button>`;
  }
}

function renderArchiveDetail(item) {
  const box = $('#archive-detail');
  if (!box || !item) return;
  const attachments = (item.attachments || []).map((att) => `
    <div class="archive-att ${att.skipped ? 'skipped' : ''}">
      <span class="archive-att-name">${att.filename || 'файл'}</span>
      <span class="archive-att-type">${att.content_type || ''}</span>
      <span class="archive-att-size">${fmtBytes(att.size_bytes)}</span>
      <span class="archive-att-state">${att.skipped ? 'только метаданные' : (att.storage_path ? 'на диске' : '—')}</span>
    </div>`).join('');
  box.innerHTML = `
    <div class="archive-detail-head">
      <div>
        <h2>${item.subject || '(без темы)'}</h2>
        <div class="archive-detail-meta">
          <span>${item.from_name || ''} &lt;${item.from_email || ''}&gt;</span>
          <span>${String(item.date_iso || '').slice(0, 16).replace('T', ' ')}</span>
          <span class="archive-msg-state ${item.content_state}">${ARCHIVE_CONTENT_LABELS[item.content_state] || item.content_state}</span>
          <span>${fmtBytes(item.size_bytes)}</span>
        </div>
        <div class="archive-detail-meta muted">
          <span>Папка: ${item.folder} · UID ${item.uid}</span>
          ${item.to_addrs ? `<span>Кому: ${item.to_addrs}</span>` : ''}
          ${item.cc_addrs ? `<span>Копия: ${item.cc_addrs}</span>` : ''}
        </div>
      </div>
      <button class="btn btn-sm archive-detail-close" type="button">Закрыть</button>
    </div>
    <pre class="archive-detail-body">${(item.body_text || '(текст не скачан)')}</pre>
    ${attachments ? `<div class="archive-att-list"><h3>Вложения <span class="count">${item.attachments.length}</span></h3>${attachments}</div>` : ''}
    <div class="archive-detail-path">Сырьё: <code>${item.raw_path || '—'}</code></div>`;
}

function closeArchiveDetail() {
  const box = $('#archive-detail');
  if (box) {
    box.hidden = true;
    box.innerHTML = '';
  }
  state.archive.detail = null;
}

async function loadArchiveMessages() {
  const folder = state.archive.folder || '';
  const q = state.archive.q || '';
  try {
    const data = await api(`/api/archive/messages?folder=${encodeURIComponent(folder)}&q=${encodeURIComponent(q)}&limit=30`);
    state.archive.messages = data.items || [];
  } catch (error) {
    state.archive.messages = [];
    toast(error.message || String(error), 'error');
  }
  if (state.archive.status && state.view === 'archive') renderArchive(state.archive.status);
}

async function archiveAction(path, successText) {
  try {
    const data = await api(path, { method: 'POST' });
    toast(data.message || successText, data.ok ? 'success' : 'error');
    if (data.ok) loadArchive();
  } catch (error) {
    toast(error.message || String(error), 'error');
  }
}

/* ---------- «Архив»: анализ (rule-based, локально) ---------- */
const ARCHIVE_CAT_LABELS = {
  work: 'Работа', contract: 'Договоры/акты', finance: 'Финансы', travel: 'Поездки/полисы',
  other: 'Прочее', delivery: 'Доставка', personal: 'Личное', newsletter: 'Рассылки/шум',
  registration: 'Регистрации', government: 'Госуслуги/налоги', security: 'Безопасность',
};
const ARCHIVE_CAT_CLASS = {
  work: 'gray', contract: 'blue', finance: 'green', travel: 'blue', other: 'gray',
  delivery: 'gray', personal: 'amber', newsletter: 'gray', registration: 'violet',
  government: 'red', security: 'red',
};

async function loadArchiveAnalysis() {
  try {
    const [status, report] = await Promise.all([
      api('/api/archive/analysis/status'),
      api('/api/archive/analysis/report'),
    ]);
    state.archive.analysis.status = status;
    state.archive.analysis.report = report;
    state.archive.analysis.loaded = true;
    if (status && status.running) pollArchiveAnalysis();
  } catch (error) {
    toast(error.message || String(error), 'error');
  }
  if (state.archive.status && state.view === 'archive') renderArchive(state.archive.status);
}

async function startArchiveAnalysis(force = false) {
  try {
    const data = await api(`/api/archive/analysis/start?force=${force ? 'true' : 'false'}`, { method: 'POST' });
    toast(data.message || 'Анализ запущен', data.ok ? 'success' : 'error');
    if (data.ok) {
      pollArchiveAnalysis();
    }
  } catch (error) {
    toast(error.message || String(error), 'error');
  }
}

async function pollArchiveAnalysis() {
  const tick = async () => {
    try {
      const status = await api('/api/archive/analysis/status');
      state.archive.analysis.status = status;
      if (state.view === 'archive' && state.archive.status) renderArchive(state.archive.status);
      if (status.running) {
        setTimeout(tick, 1500);
      } else {
        await loadArchiveAnalysis();
      }
    } catch (_) { /* тихо */ }
  };
  tick();
}

async function loadArchiveAnalysisItems() {
  const a = state.archive.analysis;
  const q = state.archive.q || '';
  try {
    const data = await api(`/api/archive/analysis/items?category=${encodeURIComponent(a.category || '')}&min_importance=${Number(a.minImportance || 0)}&q=${encodeURIComponent(q)}&work_domain=${a.workDomain ? '1' : ''}&limit=100`);
    a.items = data.items || [];
  } catch (error) {
    a.items = [];
    toast(error.message || String(error), 'error');
  }
  if (state.archive.status && state.view === 'archive') renderArchive(state.archive.status);
}

function renderArchiveAnalysis() {
  const a = state.archive.analysis;
  const st = a.status;
  const report = a.report;
  if (!st) {
    return `<div class="archive-analysis"><div class="loading-line">Анализ ещё не загружен</div></div>`;
  }
  const running = st.running;
  const analyzed = Number(st.analyzed || (report && report.total_analyzed) || 0);
  const total = Number(st.messages_total || 0);
  const pct = total ? Math.min(100, Math.round((analyzed / total) * 100)) : 0;
  const head = `
    <div class="archive-analysis-head">
      <div>
        <h3>Изучение архива <span class="count">${analyzed}/${total || '—'}</span></h3>
        <div class="archive-analysis-sub">${running ? (st.message || 'Анализ…') : (analyzed ? 'Локальный rule-based разбор: категории, важность, регистрации, риски.' : 'Анализ ещё не запускался. Работает локально, без LLM и сети.')}</div>
      </div>
      <div class="archive-analysis-actions">
        <button class="btn btn-sm" id="archive-analysis-run" type="button"${running ? ' disabled' : ''}>${analyzed ? 'Обновить анализ' : 'Запустить анализ'}</button>
        <button class="btn btn-sm btn-ghost" id="archive-analysis-refresh" type="button">Обновить отчёт</button>
        <button class="btn btn-sm btn-ghost" id="archive-extract-registries" type="button">Переизвлечь реестры</button>
      </div>
    </div>
    ${running ? `<div class="archive-bar big"><span class="archive-bar-fill" style="width:${pct}%"></span></div>
      <div class="archive-progress-text"><strong>${pct}%</strong> · ${st.message || ''}</div>` : ''}`;

  if (!report || !report.total_analyzed) {
    return `<div class="archive-analysis">${head}</div>`;
  }

  const cats = (report.categories || []).map((c) => {
    const label = ARCHIVE_CAT_LABELS[c.category] || c.category;
    const cls = ARCHIVE_CAT_CLASS[c.category] || 'gray';
    const active = a.category === c.category ? ' active' : '';
    return `<button type="button" class="archive-cat-chip ${cls}${active}" data-cat="${c.category}">
      <b>${c.n}</b> ${label} <small>ср. ${c.avg_imp}</small>
    </button>`;
  }).join('');

  const viewBtns = [
    ['report', 'Отчёт'], ['important', 'Важное'], ['registrations', 'Регистрации'], ['accounts', 'Аккаунты'], ['contracts', 'Договоры/оплаты'], ['sensitive', 'Чувствительное'], ['people', 'Люди']
  ].map(([v, label]) => `<button type="button" class="seg${a.view === v ? ' active' : ''}" data-aview="${v}">${label}</button>`).join('');

  let body = '';
  if (a.category || a.workDomain) {
    body = renderArchiveAnalysisItems(a.items || [], a.workDomain ? 'Нет рабочих писем.' : 'Нет писем по выбранной категории.');
  } else if (a.view === 'important') body = renderArchiveAnalysisItems(report.important || [], 'Нет важных писем (importance >= 7).');
  else if (a.view === 'registrations') body = renderArchiveAnalysisRegs(report.registrations || []);
  else if (a.view === 'accounts') body = renderArchiveAccounts(a.accounts || [], a.accountsSummary);
  else if (a.view === 'contracts') body = renderArchiveContracts(a.contracts || [], a.contractsSummary);
  else if (a.view === 'sensitive') body = renderArchiveAnalysisItems(report.sensitive || [], 'Чувствительных писем не найдено.');
  else if (a.view === 'people') body = renderArchiveAnalysisPeople(report.top_people || []);
  else body = renderArchiveAnalysisReport(report);

  const workBtn = `<button class="btn btn-ghost btn-sm ${a.workDomain ? 'active' : ''}" id="archive-work-filter" type="button">${a.workDomain ? '✓ ' : ''}Только рабочие (albion.su)</button>`;
  const catFilter = (a.category || a.workDomain) ? `<div class="archive-analysis-filter">${a.category ? `Фильтр: <b>${ARCHIVE_CAT_LABELS[a.category] || a.category}</b>` : ''} ${a.workDomain ? '<b>Рабочие домены albion.su</b>' : ''} <span class="muted">${(a.items || []).length} писем</span> <button class="btn btn-ghost btn-sm" id="archive-cat-clear" type="button">Сбросить</button></div>` : `<div class="archive-analysis-filter">${workBtn}</div>`;

  return `<div class="archive-analysis">
    ${head}
    <div class="archive-analysis-cats">${cats}</div>
    ${catFilter}
    <div class="segmented archive-analysis-views">${viewBtns}</div>
    ${body}
  </div>`;
}

function renderArchiveAnalysisReport(report) {
  const years = (report.years || []).map((y) => `
    <div class="archive-year-row">
      <span class="archive-year">${y.y}</span>
      <span class="archive-year-n">${y.n} писем</span>
      <span class="archive-year-imp">${y.important_n || 0} важных</span>
    </div>`).join('');
  const important = (report.important || []).slice(0, 8);
  const regs = (report.registrations || []).slice(0, 6);
  return `
    <div class="archive-report-grid">
      <div class="archive-report-block">
        <h4>По годам</h4>
        <div class="archive-years">${years || '<div class="muted">Нет данных</div>'}</div>
      </div>
      <div class="archive-report-block">
        <h4>Важное (топ)</h4>
        ${renderArchiveAnalysisItems(important, 'Нет данных', true)}
      </div>
      <div class="archive-report-block">
        <h4>Регистрации / аккаунты</h4>
        ${renderArchiveAnalysisRegs(regs, true)}
      </div>
    </div>`;
}

function renderArchiveAnalysisItems(items, emptyText, compact = false) {
  if (!items.length) return `<div class="loading-line">${emptyText}</div>`;
  return `<div class="archive-analysis-list ${compact ? 'compact' : ''}">${items.map((item) => {
    const cat = ARCHIVE_CAT_LABELS[item.category] || item.category || '';
    const imp = Number(item.importance || 0);
    const impCls = imp >= 8 ? 'red' : imp >= 6 ? 'amber' : 'gray';
    return `<div class="archive-msg archive-analysis-item" data-id="${item.id}">
      <span class="archive-msg-date">${String(item.date_iso || '').slice(0, 10)}</span>
      <span class="archive-badge ${impCls}">${imp}</span>
      <span class="archive-badge ${ARCHIVE_CAT_CLASS[item.category] || 'gray'}">${cat}</span>
      <span class="archive-msg-from">${item.from_name || item.from_email || ''}</span>
      <span class="archive-msg-subject">${item.subject || '(без темы)'}</span>
      <span class="archive-msg-snippet">${item.reason || item.snippet || ''}</span>
    </div>`;
  }).join('')}</div>`;
}

function renderArchiveAnalysisRegs(items, compact = false) {
  if (!items.length) return `<div class="loading-line">Регистраций не найдено.</div>`;
  return `<div class="archive-analysis-list ${compact ? 'compact' : ''}">${items.map((item) => {
    const ent = item.entities || {};
    const links = (ent.confirm_links || []).slice(0, 1).map((u) => `<span class="archive-reg-link" title="${u.replace(/"/g,'&quot;')}">ссылка</span>`).join('');
    return `<div class="archive-msg archive-analysis-item" data-id="${item.id}">
      <span class="archive-msg-date">${String(item.date_iso || '').slice(0, 10)}</span>
      <span class="archive-badge violet">регистрация</span>
      <span class="archive-msg-from">${item.from_email || ''}</span>
      <span class="archive-msg-subject">${item.subject || '(без темы)'}</span>
      <span class="archive-msg-snippet">${item.reason || ''} ${links}</span>
    </div>`;
  }).join('')}</div>`;
}

function renderArchiveAnalysisPeople(items) {
  if (!items.length) return `<div class="loading-line">Нет данных.</div>`;
  return `<div class="archive-people">${items.map((p) => `
    <div class="archive-person">
      <span class="archive-person-name">${p.name || p.email || ''}</span>
      <span class="archive-person-email">${p.email || ''}</span>
      <span class="archive-person-n">${p.n} писем</span>
      <span class="archive-person-imp">${p.important_n || 0} важных</span>
      <span class="archive-person-last">${String(p.last_date || '').slice(0, 10)}</span>
    </div>`).join('')}</div>`;
}

async function loadArchiveAccounts() {
  try {
    const data = await api('/api/archive/analysis/accounts?limit=300');
    state.archive.analysis.accounts = data.items || [];
    state.archive.analysis.accountsSummary = data.summary || null;
  } catch (error) {
    state.archive.analysis.accounts = [];
    toast(error.message || String(error), 'error');
  }
  if (state.archive.status && state.view === 'archive') renderArchive(state.archive.status);
}

function renderArchiveAccounts(items, summary) {
  if (!items) return `<div class="loading-line"><span class="spinner"></span>Загрузка реестра аккаунтов…</div>`;
  if (!items.length) return `<div class="loading-line">Аккаунты/регистрации не найдены. Нажмите «Обновить анализ», затем повторите извлечение.</div>`;
  const kinds = (summary?.by_kind || []).map((k) => `<span class="archive-chip"><b>${k.n}</b>${k.kind || 'аккаунт'}</span>`).join('');
  const rows = items.slice(0, 200).map((a) => `
    <div class="archive-msg archive-account-row" data-id="${a.message_id || ''}">
      <span class="archive-msg-date">${String(a.event_date || '').slice(0, 10)}</span>
      <span class="archive-badge violet">${a.kind || 'аккаунт'}</span>
      <span class="archive-msg-from">${a.service || a.domain || ''}</span>
      <span class="archive-msg-subject">${a.email_used || ''}</span>
      <span class="archive-msg-snippet">${a.subject || ''}</span>
    </div>`).join('');
  return `<div class="archive-accounts">
    <div class="archive-chips">${kinds}</div>
    <div class="archive-analysis-list">${rows}</div>
  </div>`;
}

async function loadArchiveContracts() {
  try {
    const data = await api('/api/archive/analysis/contracts?limit=300');
    state.archive.analysis.contracts = data.items || [];
    state.archive.analysis.contractsSummary = data.summary || null;
  } catch (error) {
    state.archive.analysis.contracts = [];
    toast(error.message || String(error), 'error');
  }
  if (state.archive.status && state.view === 'archive') renderArchive(state.archive.status);
}

function renderArchiveContracts(items, summary) {
  if (!items) return `<div class="loading-line"><span class="spinner"></span>Загрузка реестра договоров/оплат…</div>`;
  if (!items.length) return `<div class="loading-line">Записей не найдено.</div>`;
  const kinds = (summary?.by_kind || []).map((k) => `<span class="archive-chip"><b>${k.n}</b>${k.kind || ''}</span>`).join('');
  const rows = items.slice(0, 200).map((a) => `
    <div class="archive-msg archive-account-row" data-id="${a.message_id || ''}">
      <span class="archive-msg-date">${String(a.event_date || '').slice(0, 10)}</span>
      <span class="archive-badge blue">${a.kind || ''}</span>
      <span class="archive-msg-from">${a.counterparty || a.domain || ''}</span>
      <span class="archive-msg-subject">${a.amount || a.ref || ''}</span>
      <span class="archive-msg-snippet">${a.subject || ''}</span>
    </div>`).join('');
  return `<div class="archive-accounts">
    <div class="archive-chips">${kinds}</div>
    <div class="archive-analysis-list">${rows}</div>
  </div>`;
}

/* ---------- navigation & events ---------- */
function switchView(view) {
  state.view = view;
  document.body.dataset.view = view;
  syncSearchInput();
  $$('.tab').forEach((tab) => tab.classList.toggle('active', tab.dataset.view === view));
  $$('#app-footer .footer-block').forEach((block) => {
    block.classList.toggle('active', block.dataset.for === view);
  });
  $('#view-emails').hidden = view !== 'emails';
  $('#view-digest').hidden = view !== 'digest';
  $('#view-news').hidden = view !== 'news';
  $('#view-senders').hidden = view !== 'senders';
  $('#view-reminders').hidden = view !== 'reminders';
  $('#view-threads').hidden = view !== 'threads';
  $('#view-archive').hidden = view !== 'archive';
  if (view === 'digest') switchDigestMode(state.digest.mode);
  if (view === 'news' && !state.news.loaded) loadNews();
  if (view === 'senders' && !state.senders.loaded) loadSenders();
  if (view === 'reminders' && !state.reminders.loaded) loadReminders();
  if (view === 'threads') loadThreads(true);
  if (view === 'archive') {
    loadArchive();
    if (state.archive.messages === null) loadArchiveMessages();
    if (!state.archive.analysis.loaded) loadArchiveAnalysis();
  }
  scheduleUiStateSave();
}

function closeTabsMenu() {
  const nav = $('#tabs-nav');
  if (nav) nav.classList.remove('menu-open');
  const button = $('#menu-btn');
  if (button) button.setAttribute('aria-expanded', 'false');
}

function closeDaysDropdown() {
  const dropdown = $('#digest-days-dropdown');
  if (!dropdown) return;
  dropdown.classList.remove('open');
  const strip = $('#digest-days-strip');
  if (strip) strip.hidden = true;
  const toggle = $('#digest-days-toggle');
  if (toggle) toggle.setAttribute('aria-expanded', 'false');
}

const SEARCH_PLACEHOLDERS = {
  emails: 'Умный поиск: слово, "фраза", от:адрес, бренд:Лавка, дата:декабрь, сигнал:запуск…',
  senders: 'Поиск по адресам и доменам…',
  threads: 'Поиск по цепочкам…',
  news: 'Поиск по новостям…',
  digest: 'Поиск по выжимке дня…',
  reminders: 'Поиск по напоминаниям…',
  archive: 'Поиск по скачанному архиву: тема, адрес, текст…',
};

function searchQueryFor(view) {
  if (view === 'senders') return state.senders.q || '';
  if (view === 'threads') return state.threads.q || '';
  if (view === 'news') return state.news.q || '';
  if (view === 'digest') return state.digest.q || '';
  if (view === 'reminders') return state.reminders.q || '';
  if (view === 'archive') return state.archive.q || '';
  return state.filters.q || '';
}

function syncSearchInput() {
  const el = $('#search');
  if (!el) return;
  el.value = searchQueryFor(state.view);
  el.placeholder = SEARCH_PLACEHOLDERS[state.view] || SEARCH_PLACEHOLDERS.emails;
  hideSearchSuggestions();
}

/* ---------- подсказки умного поиска ---------- */

const SEARCH_FIELD_ALIASES = {
  'от': 'from', from: 'from', 'кому': 'to', to: 'to',
  'тема': 'subject', subject: 'subject', 'бренд': 'brand', brand: 'brand',
  'клиент': 'client', client: 'client', 'менеджер': 'manager', manager: 'manager',
  'категория': 'category', category: 'category', 'папка': 'folder', folder: 'folder',
  'сигнал': 'signal', signal: 'signal', 'файл': 'attachment', 'вложение': 'attachment',
  attachment: 'attachment', 'дата': 'date', date: 'date',
  'с': 'since', since: 'since', 'до': 'until', until: 'until',
};

const SUGGESTION_TYPE_LABELS = {
  brand: 'Бренд', client: 'Клиент', manager: 'Менеджер', category: 'Категория',
  folder: 'Папка', from: 'Отправитель', subject: 'Тема', signal: 'Сигнал',
  date: 'Дата', attachment: 'Файл',
};

let suggestItems = [];
let suggestActive = -1;
let suggestSeq = 0;
let suggestTimer = null;
let suggestSuppressedValue = null;
let layoutTimer = null;
let layoutSeq = 0;
let layoutAppliedValue = null;

function hideSearchSuggestions() {
  const box = $('#search-suggestions');
  if (box) {
    box.hidden = true;
    box.innerHTML = '';
  }
  suggestItems = [];
  suggestActive = -1;
}

function searchSuggestionContext() {
  const input = $('#search');
  if (!input) return null;
  const caret = input.selectionStart ?? input.value.length;
  const upto = input.value.slice(0, caret);
  const aliases = Object.keys(SEARCH_FIELD_ALIASES).sort((a, b) => b.length - a.length).join('|');
  const quoted = upto.match(new RegExp(`(^|\\s)(${aliases}):"([^"]*)$`, 'i'));
  if (quoted) {
    const field = SEARCH_FIELD_ALIASES[quoted[2].toLowerCase()];
    if (field) {
      return {
        field,
        fragment: quoted[3],
        replaceStart: quoted.index + quoted[1].length,
        caret,
      };
    }
  }
  const tokenStart = Math.max(upto.lastIndexOf(' '), upto.lastIndexOf('\n')) + 1;
  const token = upto.slice(tokenStart);
  const operator = token.match(/^([^\s:]+):([^\s]*)$/);
  if (operator && SEARCH_FIELD_ALIASES[operator[1].toLowerCase()]) {
    return {
      field: SEARCH_FIELD_ALIASES[operator[1].toLowerCase()],
      fragment: operator[2],
      replaceStart: tokenStart,
      caret,
    };
  }
  return {
    field: '',
    fragment: token.replace(/^["']|["']$/g, ''),
    replaceStart: tokenStart,
    caret,
  };
}

function renderSearchSuggestions() {
  const box = $('#search-suggestions');
  if (!box) return;
  if (!suggestItems.length) {
    box.hidden = true;
    box.innerHTML = '';
    return;
  }
  box.innerHTML = suggestItems.map((item, idx) => `
    <button type="button" role="option" aria-selected="${idx === suggestActive}"
      class="suggestion-item${idx === suggestActive ? ' active' : ''}" data-suggest-idx="${idx}">
      <span class="suggestion-type">${esc(SUGGESTION_TYPE_LABELS[item.type] || item.type || '')}</span>
      <span class="suggestion-label">${esc(item.label || item.query || '')}</span>
    </button>`).join('');
  box.hidden = false;
}

async function loadSearchSuggestions() {
  const input = $('#search');
  if (!input || document.activeElement !== input) return;
  if (suggestSuppressedValue !== null && input.value !== suggestSuppressedValue) {
    suggestSuppressedValue = null;
  }
  if (input.value === suggestSuppressedValue) return;
  if (!['emails', 'threads'].includes(state.view)) {
    hideSearchSuggestions();
    return;
  }
  const ctx = searchSuggestionContext();
  if (!ctx) return;
  const seq = ++suggestSeq;
  try {
    const params = new URLSearchParams({ q: ctx.fragment, field: ctx.field || '' });
    const data = await api(`/api/search-suggestions?${params.toString()}`);
    if (seq !== suggestSeq || document.activeElement !== input) return;
    const fresh = searchSuggestionContext();
    if (!fresh || fresh.fragment !== ctx.fragment || fresh.replaceStart !== ctx.replaceStart) return;
    suggestItems = (data.items || []).map((item) => ({
      ...item, replaceStart: fresh.replaceStart, caret: fresh.caret,
    }));
    suggestActive = -1;
    renderSearchSuggestions();
  } catch (e) { /* подсказки не критичны */ }
}

function scheduleSearchSuggestions() {
  clearTimeout(suggestTimer);
  if (state.view === 'archive') { hideSearchSuggestions(); return; }
  suggestTimer = setTimeout(loadSearchSuggestions, 180);
}

function applySearchSuggestion(item) {
  const input = $('#search');
  if (!input || !item) return;
  input.value = input.value.slice(0, item.replaceStart) + item.query + input.value.slice(item.caret);
  suggestSuppressedValue = input.value;
  const pos = item.replaceStart + item.query.length;
  hideSearchSuggestions();
  input.focus();
  try { input.setSelectionRange(pos, pos); } catch (e) { /* ignore */ }
  input.dispatchEvent(new Event('input', { bubbles: true }));
}

/* ---------- автопереключение раскладки клавиатуры ---------- */

const LAYOUT_EN_TO_RU = {
  q: 'й', w: 'ц', e: 'у', r: 'к', t: 'е', y: 'н', u: 'г', i: 'ш', o: 'щ', p: 'з',
  '[': 'х', ']': 'ъ', a: 'ф', s: 'ы', d: 'в', f: 'а', g: 'п', h: 'р', j: 'о', k: 'л',
  l: 'д', ';': 'ж', "'": 'э', z: 'я', x: 'ч', c: 'с', v: 'м', b: 'и', n: 'т', m: 'ь',
  ',': 'б', '.': 'ю', '`': 'ё', '/': '.',
};
const LAYOUT_RU_TO_EN = {};
Object.entries(LAYOUT_EN_TO_RU).forEach(([en, ru]) => { LAYOUT_RU_TO_EN[ru] = en; });

function convertLayoutText(text, map) {
  let out = '';
  let changed = false;
  for (const ch of text) {
    const low = ch.toLowerCase();
    const mapped = map[low];
    if (mapped) {
      out += ch === low ? mapped : mapped.toUpperCase();
      changed = true;
    } else {
      out += ch;
    }
  }
  return changed ? out : null;
}

function layoutCandidateForValue(value) {
  const letters = value.replace(/[^A-Za-zА-Яа-яЁё]/g, '');
  if (letters.length < 3) return null;
  const hasRu = /[А-Яа-яЁё]/.test(value);
  const hasEn = /[A-Za-z]/.test(value);
  if (hasRu && !hasEn) return convertLayoutText(value, LAYOUT_RU_TO_EN);
  if (hasEn && !hasRu) return convertLayoutText(value, LAYOUT_EN_TO_RU);
  return null;
}

function layoutFixCandidate(query) {
  const aliases = new Set(Object.keys(SEARCH_FIELD_ALIASES));
  return query.split(/(\s+)/).map((part) => {
    if (!part || /^\s+$/.test(part)) return part;
    const colon = part.indexOf(':');
    if (colon > 0) {
      const prefix = part.slice(0, colon);
      const rest = part.slice(colon + 1);
      if (aliases.has(prefix.toLowerCase())) {
        const quoted = rest.startsWith('"');
        const body = quoted ? rest.slice(1) : rest;
        const conv = layoutCandidateForValue(body);
        return conv ? `${prefix}:${quoted ? '"' : ''}${conv}` : part;
      }
      const prefixConv = convertLayoutText(
        prefix, /[А-Яа-яЁё]/.test(prefix) ? LAYOUT_RU_TO_EN : LAYOUT_EN_TO_RU);
      if (prefixConv && aliases.has(prefixConv.toLowerCase())) {
        const map = /[А-Яа-яЁё]/.test(prefix) ? LAYOUT_RU_TO_EN : LAYOUT_EN_TO_RU;
        const quoted = rest.startsWith('"');
        const body = quoted ? rest.slice(1) : rest;
        const convBody = layoutCandidateForValue(body);
        const convertedBody = convBody && convertLayoutText(body, map) === convBody
          ? convBody : body;
        return `${prefixConv}:${quoted ? '"' : ''}${convertedBody}`;
      }
      return part;
    }
    return layoutCandidateForValue(part) || part;
  }).join('');
}

async function checkWrongLayout() {
  const input = $('#search');
  if (!input) return;
  const value = input.value;
  if (!value.trim() || value === layoutAppliedValue) return;
  const serverView = ['emails', 'threads'].includes(state.view);
  if (serverView) {
    const currentQ = state.view === 'threads' ? state.threads.q : state.filters.q;
    const currentTotal = state.view === 'threads' ? state.threads.total : state.emails.total;
    if (currentQ === value.trim() && currentTotal > 0) return;
  }
  const candidate = layoutFixCandidate(value);
  if (!candidate || candidate === value) return;
  const seq = ++layoutSeq;
  try {
    const data = await api(`/api/emails?q=${encodeURIComponent(candidate)}&limit=1`);
    if (seq !== layoutSeq || input.value !== value) return;
    if (!data.total) return;
    if (!serverView) {
      const original = await api(`/api/emails?q=${encodeURIComponent(value)}&limit=1`);
      if (seq !== layoutSeq || input.value !== value || original.total) return;
    }
    layoutAppliedValue = candidate;
    const start = input.selectionStart;
    const end = input.selectionEnd;
    input.value = candidate;
    try { input.setSelectionRange(start, end); } catch (e) { /* ignore */ }
    hideSearchSuggestions();
    input.dispatchEvent(new Event('input', { bubbles: true }));
  } catch (e) { /* ignore */ }
}

function scheduleLayoutFix() {
  clearTimeout(layoutTimer);
  if (state.view === 'archive') return;
  layoutTimer = setTimeout(checkWrongLayout, 650);
}

function bindEvents() {
  $$('.tab').forEach((tab) => tab.addEventListener('click', () => {
    switchView(tab.dataset.view);
    closeTabsMenu();
  }));

  const menuBtn = $('#menu-btn');
  if (menuBtn) {
    menuBtn.addEventListener('click', (event) => {
      event.stopPropagation();
      const nav = $('#tabs-nav');
      const open = nav.classList.toggle('menu-open');
      menuBtn.setAttribute('aria-expanded', String(open));
    });
    document.addEventListener('click', (event) => {
      if (!event.target.closest('#tabs-nav') && !event.target.closest('#menu-btn')) closeTabsMenu();
    });
  }

  const search = $('#search');
  let searchTimer;
  search.addEventListener('input', () => {
    clearTimeout(searchTimer);
    scheduleSearchSuggestions();
    scheduleLayoutFix();
    searchTimer = setTimeout(() => {
      const typed = search.value;
      if (state.view === 'senders') {
        state.senders.q = typed.trim();
        renderSenders();
        scheduleUiStateSave();
        return;
      }
      if (state.view === 'threads') {
        state.threads.q = typed.trim();
        loadThreads(true);
        scheduleUiStateSave();
        return;
      }
      if (state.view === 'news') {
        state.news.q = typed.trim();
        renderNews();
        scheduleUiStateSave();
        return;
      }
      if (state.view === 'digest') {
        state.digest.q = typed.trim();
        if (state.digest.mode === 'brand') {
          if (state.digest.brand.data) renderDigestBrand(state.digest.brand.data);
        } else if (state.digest.day.data) {
          renderDigestDay(state.digest.day.data);
        }
        scheduleUiStateSave();
        return;
      }
      if (state.view === 'reminders') {
        state.reminders.q = typed.trim();
        if (state.reminders.data) {
          renderReminders(state.reminders.data.items, state.reminders.data.tagged);
        } else if (!state.reminders.loaded) {
          loadReminders();
        }
        scheduleUiStateSave();
        return;
      }
      if (state.view === 'archive') {
        state.archive.q = typed.trim();
        loadArchiveMessages();
        scheduleUiStateSave();
        return;
      }
      readFilters();
      loadEmails(true);
    }, 300);
  });

  search.addEventListener('focus', () => {
    clearTimeout(suggestTimer);
    suggestTimer = setTimeout(loadSearchSuggestions, 120);
  });
  search.addEventListener('blur', () => hideSearchSuggestions());
  search.addEventListener('keydown', (event) => {
    const box = $('#search-suggestions');
    if (!box || box.hidden || !suggestItems.length) return;
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      const delta = event.key === 'ArrowDown' ? 1 : -1;
      suggestActive = suggestActive < 0
        ? (delta > 0 ? 0 : suggestItems.length - 1)
        : (suggestActive + delta + suggestItems.length) % suggestItems.length;
      renderSearchSuggestions();
    } else if (event.key === 'Enter' && suggestActive >= 0) {
      event.preventDefault();
      applySearchSuggestion(suggestItems[suggestActive]);
    } else if (event.key === 'Escape') {
      hideSearchSuggestions();
    }
  });

  const suggestionsBox = $('#search-suggestions');
  if (suggestionsBox) {
    suggestionsBox.addEventListener('mousedown', (event) => {
      const button = event.target.closest('[data-suggest-idx]');
      if (button) {
        event.preventDefault();
        applySearchSuggestion(suggestItems[Number(button.dataset.suggestIdx)]);
      }
    });
  }
  document.addEventListener('click', (event) => {
    if (!event.target.closest('.topbar-search')) hideSearchSuggestions();
  });

  ['#filter-client', '#filter-manager', '#filter-category', '#filter-folder',
    '#filter-signal', '#filter-sent', '#filter-date-from', '#filter-date-to',
    '#filter-attachments', '#filter-links'].forEach((selector) => {
    $(selector).addEventListener('change', () => {
      readFilters();
      loadEmails(true);
    });
  });

  $('#reset-filters').addEventListener('click', () => {
    $('#search').value = '';
    $('#filter-client').value = '';
    $('#filter-manager').value = '';
    $('#filter-category').value = '';
    $('#filter-folder').value = '';
    $('#filter-signal').value = '';
    $('#filter-sent').checked = false;
    $('#filter-date-from').value = '';
    $('#filter-date-to').value = '';
    $('#filter-attachments').checked = false;
    $('#filter-links').checked = false;
    readFilters();
    loadEmails(true);
  });

  $('#email-list').addEventListener('click', (event) => {
    const card = event.target.closest('.email-card');
    if (card) openEmail(Number(card.dataset.id));
  });

  $('#threads-list').addEventListener('click', (event) => {
    const card = event.target.closest('.thread-card');
    if (card) openEmail(Number(card.dataset.latestEmail));
  });

  document.addEventListener('click', (event) => {
    const el = event.target.closest('[data-action]');
    if (!el) return;
    const action = el.dataset.action;
    if (action === 'open-email') {
      event.preventDefault();
      openEmail(Number(el.dataset.id));
    } else if (action === 'check-link') {
      event.preventDefault();
      checkLink(Number(el.dataset.id), el);
    } else if (action === 'analyze-email') {
      event.preventDefault();
      reanalyzeEmail(Number(el.dataset.id), el);
    } else if (action === 'analyze-thread') {
      event.preventDefault();
      analyzeThread(el.dataset.thread, el);
    } else if (action === 'news-more') {
      event.preventDefault();
      state.news.limit += 50;
      renderNews();
    } else if (action === 'sender-filter') {
      event.preventDefault();
      const email = el.dataset.email || '';
      $('#search').value = '';
      readFilters();
      state.filters.from_email = email;
      switchView('emails');
      loadEmails(true);
      toast(`Письма от ${email}`);
    } else if (action === 'clear-from-filter') {
      event.preventDefault();
      state.filters.from_email = '';
      loadEmails(true);
    } else if (action === 'sender-domain') {
      event.preventDefault();
      state.senders.q = el.dataset.domain || '';
      const input = $('#sender-search');
      if (input) input.value = state.senders.q;
      renderSenders();
    } else if (action === 'close-detail') {
      event.preventDefault();
      $('#detail-pane').classList.remove('open');
    }
  });

  $$('#reminder-range .seg').forEach((button) => {
    button.addEventListener('click', () => {
      $$('#reminder-range .seg').forEach((btn) => btn.classList.remove('active'));
      button.classList.add('active');
      state.reminders.days = Number(button.dataset.days);
      loadReminders();
      scheduleUiStateSave();
    });
  });

  $$('#digest-mode .seg').forEach((button) => {
    button.addEventListener('click', () => switchDigestMode(button.dataset.mode));
  });

  $('#digest-day-prev').addEventListener('click', () => {
    const data = state.digest.day.data;
    if (data && data.prev_date) loadDigestDay(data.prev_date);
  });
  $('#digest-day-next').addEventListener('click', () => {
    const data = state.digest.day.data;
    if (data && data.next_date) loadDigestDay(data.next_date);
  });
  $('#digest-day-latest').addEventListener('click', () => {
    loadDigestDay(state.digest.meta.date_max || '');
  });
  $('#digest-day-date').addEventListener('change', (event) => {
    if (event.target.value) loadDigestDay(event.target.value);
  });

  const daysToggle = $('#digest-days-toggle');
  if (daysToggle) {
    daysToggle.addEventListener('click', (event) => {
      event.stopPropagation();
      const dropdown = $('#digest-days-dropdown');
      const strip = $('#digest-days-strip');
      const open = strip.hasAttribute('hidden');
      if (open) {
        dropdown.classList.add('open');
        strip.hidden = false;
        daysToggle.setAttribute('aria-expanded', 'true');
      } else {
        closeDaysDropdown();
      }
    });
    document.addEventListener('click', (event) => {
      if (!event.target.closest('#digest-days-dropdown')) closeDaysDropdown();
    });
    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') closeDaysDropdown();
    });
  }

  $$('#digest-period-presets .seg').forEach((button) => {
    button.addEventListener('click', () => {
      setDigestPreset(button.dataset.days);
      loadDigestBrand();
    });
  });
  ['#digest-from', '#digest-to'].forEach((selector) => {
    $(selector).addEventListener('change', () => {
      state.digest.brand.preset = '';
      $$('#digest-period-presets .seg').forEach((button) => button.classList.remove('active'));
    });
  });
  $('#digest-brand-select').addEventListener('change', () => {
    state.digest.brand.name = $('#digest-brand-select').value;
    loadDigestBrand();
  });
  $('#digest-brand-apply').addEventListener('click', () => {
    state.digest.brand.preset = '';
    $$('#digest-period-presets .seg').forEach((button) => button.classList.remove('active'));
    loadDigestBrand();
  });
  document.addEventListener('click', (event) => {
    const dayButton = event.target.closest('[data-digest-day]');
    if (dayButton) {
      loadDigestDay(dayButton.dataset.digestDay);
      closeDaysDropdown();
      return;
    }
    const moreButton = event.target.closest('[data-action="digest-more"]');
    if (moreButton) {
      state.digest.brand.limit += 30;
      if (state.digest.brand.data) renderDigestBrand(state.digest.brand.data);
    }
  });

  document.addEventListener('change', (event) => {
    const all = event.target.closest('[data-domain-all]');
    const one = event.target.closest('[data-domain]');
    if (!all && !one) return;
    if (all) {
      state.senders.domains = all.checked ? senderDomainNames() : [];
    } else {
      const domain = one.dataset.domain;
      const current = new Set(selectedSenderDomains());
      if (one.checked) current.add(domain); else current.delete(domain);
      state.senders.domains = Array.from(current);
    }
    renderSenders();
    scheduleUiStateSave();
  });

  $('#news-sort').addEventListener('change', (event) => {
    state.news.sort = event.target.value === 'old' ? 'old' : 'new';
    renderNews();
    scheduleUiStateSave();
  });

  [['news', loadNews], ['senders', loadSenders]].forEach(([prefix, loader]) => {
    $$(`#${prefix}-period-presets .seg`).forEach((button) => {
      button.addEventListener('click', () => {
        $$(`#${prefix}-period-presets .seg`).forEach((btn) => btn.classList.remove('active'));
        button.classList.add('active');
        setPeriodPreset(prefix, button.dataset.days);
        loader();
      });
    });
    [`#${prefix}-from`, `#${prefix}-to`].forEach((selector) => {
      $(selector).addEventListener('change', () => {
        $$(`#${prefix}-period-presets .seg`).forEach((btn) => btn.classList.remove('active'));
      });
    });
    $(`#${prefix}-apply`).addEventListener('click', () => {
      $$(`#${prefix}-period-presets .seg`).forEach((btn) => btn.classList.remove('active'));
      loader();
    });
  });

  let senderTimer;
  $('#sync-btn').addEventListener('click', triggerSync);
  $('#notify-btn').addEventListener('click', toggleNotifications);
  $('#archive-start').addEventListener('click', () => archiveAction('/api/archive/sync', 'Загрузка запущена'));
  $('#archive-backfill').addEventListener('click', () => archiveAction('/api/archive/backfill', 'Докачка запущена'));
  $('#archive-analyze').addEventListener('click', () => {
    if (state.archive.analysis && state.archive.analysis.status && state.archive.analysis.status.running) {
      toast('Анализ уже идёт', 'info');
      return;
    }
    startArchiveAnalysis(false);
  });
  $('#archive-stop').addEventListener('click', () => archiveAction('/api/archive/stop', 'Остановка запрошена'));
  const archiveApplyFilters = () => {
    const cls = $('#archive-filter-class');
    if (cls) state.archive.filters.class = cls.value;
    const errors = $('#archive-filter-errors');
    if (errors) state.archive.filters.onlyErrors = errors.checked;
    const empty = $('#archive-filter-empty');
    if (empty) state.archive.filters.hideEmpty = empty.checked;
    if (state.archive.status) renderArchive(state.archive.status);
    scheduleUiStateSave();
  };
  ['#archive-filter-class', '#archive-filter-errors', '#archive-filter-empty'].forEach((selector) => {
    const el = $(selector);
    if (el) el.addEventListener('change', archiveApplyFilters);
  });
  const archiveRefresh = $('#archive-refresh');
  if (archiveRefresh) archiveRefresh.addEventListener('click', () => loadArchive());
  const archiveStatusBox = $('#archive-status');
  if (archiveStatusBox) {
    archiveStatusBox.addEventListener('click', (event) => {
      if (event.target.closest('#archive-preview-reset')) {
        state.archive.folder = '';
        loadArchiveMessages();
        return;
      }
      if (event.target.closest('#archive-analysis-run')) {
        startArchiveAnalysis(state.archive.analysis.loaded && Number((state.archive.analysis.report || {}).total_analyzed || 0) > 0);
        return;
      }
      if (event.target.closest('#archive-analysis-refresh')) {
        loadArchiveAnalysis();
        return;
      }
      if (event.target.closest('#archive-extract-registries')) {
        (async () => {
          try {
            toast('Извлекаю реестры…', 'info');
            const [a, c] = await Promise.all([
              api('/api/archive/analysis/extract-accounts', { method: 'POST' }),
              api('/api/archive/analysis/extract-contracts', { method: 'POST' }),
            ]);
            toast(`Реестры обновлены: аккаунты ${a.accounts || 0}, договоры/оплаты ${c.contracts || 0}`, 'success');
            state.archive.analysis.accounts = null;
            state.archive.analysis.contracts = null;
            if (state.archive.analysis.view === 'accounts') loadArchiveAccounts();
            if (state.archive.analysis.view === 'contracts') loadArchiveContracts();
          } catch (e) { toast(e.message || String(e), 'error'); }
        })();
        return;
      }
      if (event.target.closest('#archive-cat-clear')) {
        state.archive.analysis.category = '';
        state.archive.analysis.workDomain = false;
        state.archive.analysis.items = null;
        if (state.archive.status) renderArchive(state.archive.status);
        return;
      }
      if (event.target.closest('#archive-work-filter')) {
        state.archive.analysis.workDomain = !state.archive.analysis.workDomain;
        state.archive.analysis.category = '';
        loadArchiveAnalysisItems();
        return;
      }
      const catBtn = event.target.closest('[data-cat]');
      if (catBtn) {
        const cat = catBtn.dataset.cat || '';
        state.archive.analysis.category = state.archive.analysis.category === cat ? '' : cat;
        state.archive.analysis.view = 'report';
        loadArchiveAnalysisItems();
        return;
      }
      const aview = event.target.closest('[data-aview]');
      if (aview) {
        state.archive.analysis.view = aview.dataset.aview;
        if (aview.dataset.aview === 'accounts' && !state.archive.analysis.accounts) loadArchiveAccounts();
        if (aview.dataset.aview === 'contracts' && !state.archive.analysis.contracts) loadArchiveContracts();
        if (state.archive.status) renderArchive(state.archive.status);
        return;
      }
      const msgRow = event.target.closest('.archive-msg[data-id]');
      if (msgRow) {
        openArchiveMessage(Number(msgRow.dataset.id));
        return;
      }
      const row = event.target.closest('.archive-folder[data-folder]');
      if (row) {
        state.archive.folder = row.dataset.folder === state.archive.folder ? '' : row.dataset.folder;
        loadArchiveMessages();
      }
    });
  }
  const archiveDetail = $('#archive-detail');
  if (archiveDetail) {
    archiveDetail.addEventListener('click', (event) => {
      if (event.target.closest('.archive-detail-close')) closeArchiveDetail();
    });
  }
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') closeArchiveDetail();
  });
}

async function init() {
  bindEvents();
  setupServiceWorker();
  setNotifyStatus();
  let saved = {};
  try {
    saved = (await api('/api/ui-state')).state || {};
  } catch (error) {
    console.warn('Состояние интерфейса не загружено:', error);
  }
  applySavedUiState(saved);
  await Promise.all([loadFilters(), loadStats(), loadDigestMeta()]);
  loadArchive().catch(() => {}); // счётчик закладки «Архив»
  readFilters();
  await loadEmails(true);
  uiState.loaded = true;
  if (saved.view && saved.view !== 'emails') {
    switchView(saved.view);
    history.replaceState(null, '', location.pathname + location.search);
  } else {
    const match = /#email=(\d+)/.exec(location.hash);
    if (match) openEmail(Number(match[1]));
  }
  setupLiveEvents();
  pollSync();
  if (!('EventSource' in window)) state.timers.stats = setInterval(loadStats, 30000);
}

document.addEventListener('DOMContentLoaded', init);
