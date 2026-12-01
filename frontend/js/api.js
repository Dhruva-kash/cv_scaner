/* Thin fetch wrapper and shared UI helpers.
   Same-origin only: this page never contacts anything but its own backend. */

const API = {
  async request(path, { method = 'GET', body, raw = false } = {}) {
    const options = { method, headers: {} };
    if (body !== undefined) {
      if (body instanceof FormData) {
        options.body = body;
      } else {
        options.headers['Content-Type'] = 'application/json';
        options.body = JSON.stringify(body);
      }
    }

    let response;
    try {
      response = await fetch(path, options);
    } catch (err) {
      throw new Error(
        'Could not reach the backend. Check that the server is still running in your terminal.'
      );
    }

    if (raw) return response;

    const text = await response.text();
    let data = null;
    if (text) {
      try {
        data = JSON.parse(text);
      } catch {
        data = { detail: text };
      }
    }

    if (!response.ok) {
      const detail = data && (data.detail || data.message);
      throw new Error(detail || `Request failed with status ${response.status}`);
    }
    return data;
  },

  get(path) { return API.request(path); },
  post(path, body) { return API.request(path, { method: 'POST', body }); },
  put(path, body) { return API.request(path, { method: 'PUT', body }); },
  del(path) { return API.request(path, { method: 'DELETE' }); },
};

/* ------------------------------------------------------------- formatting */

const fmt = {
  years(value) {
    if (value === null || value === undefined) return '—';
    return `${Number(value).toFixed(1)} yrs`;
  },

  number(value, digits = 1) {
    if (value === null || value === undefined || Number.isNaN(value)) return '—';
    return Number(value).toFixed(digits);
  },

  int(value) {
    if (value === null || value === undefined) return '—';
    return Number(value).toLocaleString();
  },

  text(value, fallback = '—') {
    if (value === null || value === undefined || value === '') return fallback;
    return String(value);
  },

  bytes(value) {
    if (!value) return '0 KB';
    if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
    if (value < 1024 * 1024 * 1024) return `${(value / 1024 / 1024).toFixed(2)} MB`;
    return `${(value / 1024 / 1024 / 1024).toFixed(2)} GB`;
  },

  duration(seconds) {
    if (seconds === null || seconds === undefined) return '—';
    const total = Math.round(seconds);
    if (total < 60) return `${total}s`;
    const minutes = Math.floor(total / 60);
    const rest = total % 60;
    if (minutes < 60) return `${minutes}m ${rest}s`;
    return `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
  },

  dateTime(iso) {
    if (!iso) return '—';
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return iso;
    return date.toLocaleString(undefined, {
      day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit',
    });
  },

  scoreBand(score) {
    if (score === null || score === undefined) return 'none';
    if (score >= 90) return 'excellent';
    if (score >= 80) return 'strong';
    if (score >= 70) return 'moderate';
    return 'low';
  },

  scoreColor(score) {
    if (score === null || score === undefined) return 'var(--text-faint)';
    if (score >= 90) return 'var(--success)';
    if (score >= 80) return 'var(--primary)';
    if (score >= 70) return 'var(--warning)';
    return 'var(--danger)';
  },
};

/* Escape every value that reaches innerHTML.
   CV content is untrusted: a candidate could put markup in their own name. */
function esc(value) {
  if (value === null || value === undefined) return '';
  return String(value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/* A link the candidate supplied. esc() makes the attribute safe to parse but
   says nothing about what the scheme does, and "javascript:alert(1)" holds no
   character for esc() to touch, so the scheme is checked here as well. Only an
   absolute http(s) link or one of our own paths is handed to href. */
function safeUrl(value) {
  const url = String(value === null || value === undefined ? '' : value).trim();
  return /^(?:https?:\/\/|\/)/i.test(url) ? esc(url) : '#';
}

function scoreBadge(score) {
  if (score === null || score === undefined) {
    return '<span class="badge-score none">—</span>';
  }
  return `<span class="badge-score ${fmt.scoreBand(score)}">${fmt.number(score)}</span>`;
}

function recommendationPill(recommendation) {
  if (!recommendation) return '<span class="faint small">Not scored</span>';
  const map = {
    'Strong Match': 'ok',
    Recommended: 'info',
    Consider: 'warn',
    'Low Match': 'bad',
  };
  return `<span class="pill ${map[recommendation] || ''}">${esc(recommendation)}</span>`;
}

function meter(value, label) {
  const width = Math.max(0, Math.min(100, Number(value) || 0));
  return `<div class="meter">
    <div class="bar"><div style="width:${width}%;background:${fmt.scoreColor(value)}"></div></div>
    <span class="val">${label !== undefined ? esc(label) : `${fmt.number(value)}%`}</span>
  </div>`;
}

/* ----------------------------------------------------------------- toasts */

function toast(message, kind = '', timeout = 4600) {
  const host = document.getElementById('toasts');
  if (!host) return;
  const element = document.createElement('div');
  element.className = `toast ${kind}`;
  element.innerHTML = esc(message);
  host.appendChild(element);
  setTimeout(() => element.remove(), timeout);
}

function notify(error) {
  console.error(error);
  toast(error && error.message ? error.message : String(error), 'bad', 8000);
}

/* ----------------------------------------------------------------- layout */

function emptyState(title, message, icon = '\u{1F4C4}') {
  return `<div class="empty">
    <div class="big">${icon}</div>
    <h4>${esc(title)}</h4>
    <p>${esc(message)}</p>
  </div>`;
}

function loading(message = 'Loading…') {
  return `<div class="empty"><span class="spinner"></span>
    <p style="margin-top:12px">${esc(message)}</p></div>`;
}

function kpiCard(label, value, hint, small = false, link = null) {
  // A KPI with a `link` becomes a real button: keyboard reachable, and it
  // carries the filter it should apply when opened.
  const attributes = link
    ? ` class="kpi-card clickable" role="button" tabindex="0" data-kpi-link="${esc(link.href)}"` +
      (link.filter ? ` data-kpi-filter="${esc(JSON.stringify(link.filter))}"` : '')
    : ' class="kpi-card"';

  return `<div${attributes}>
    <div class="label">${esc(label)}</div>
    <div class="value${small ? ' small' : ''}">${value === null || value === undefined ? '—' : esc(value)}</div>
    ${hint ? `<div class="hint">${esc(hint)}</div>` : ''}
    ${link && link.go ? `<div class="go">${esc(link.go)} &rarr;</div>` : ''}
  </div>`;
}

/* Make any KPI card rendered with a link navigate, by click or keyboard. */
function wireKpiLinks() {
  document.querySelectorAll('[data-kpi-link]').forEach((card) => {
    const go = () => {
      const raw = card.dataset.kpiFilter;
      if (raw) {
        try {
          Object.assign(state.filters, emptyFilters(), JSON.parse(raw));
          state.page = 1;
        } catch { /* a malformed filter should not block navigation */ }
      }
      window.location.hash = card.dataset.kpiLink;
    };
    card.addEventListener('click', go);
    card.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); go(); }
    });
  });
}

/* ------------------------------------------------------------------ theme */

const THEME_KEY = 'localats.theme';

function currentTheme() {
  try { return localStorage.getItem(THEME_KEY) || 'light'; } catch { return 'light'; }
}

function applyTheme(theme) {
  document.documentElement.setAttribute('data-theme', theme);
  try { localStorage.setItem(THEME_KEY, theme); } catch { /* private window */ }
  const button = document.getElementById('theme-toggle');
  if (button) {
    button.textContent = theme === 'dark' ? '☀' : '☾';
    button.title = theme === 'dark' ? 'Switch to the light theme' : 'Switch to the dark theme';
  }
}

function toggleTheme() {
  applyTheme(currentTheme() === 'dark' ? 'light' : 'dark');
}

/* Debounce, so typing in a search box does not fire a request per keystroke. */
function debounce(fn, wait = 320) {
  let handle;
  return (...args) => {
    clearTimeout(handle);
    handle = setTimeout(() => fn(...args), wait);
  };
}
