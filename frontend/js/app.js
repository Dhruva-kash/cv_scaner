/* Application shell: routing, shared state, and the Dashboard / Upload views.
   Remaining views live in views.js. */

const state = {
  view: 'dashboard',
  jobId: null,
  jobs: [],
  statuses: [],
  filters: emptyFilters(),
  sortBy: 'score',
  sortDesc: true,
  page: 1,
  pageSize: 50,
  selection: new Set(),
  lastSearch: null,
  filterOptions: null,
  pollHandle: null,
  activeJobRun: null,
  llm: null,
};

function emptyFilters() {
  return {
    skills: [],
    skills_match_all: true,
    minimum_experience: null,
    maximum_experience: null,
    education_levels: [],
    degrees: [],
    institutions: [],
    locations: [],
    companies: [],
    job_titles: [],
    industries: [],
    certifications: [],
    minimum_score: null,
    maximum_score: null,
    recommendations: [],
    statuses: [],
    shortlisted_only: false,
    keywords: [],
    keyword_query: null,
  };
}

/* Strip empty values so the request body carries only real filters. */
function activeFilters() {
  const out = {};
  Object.entries(state.filters).forEach(([key, value]) => {
    if (value === null || value === undefined) return;
    if (Array.isArray(value) && value.length === 0) return;
    if (value === false && key !== 'skills_match_all') return;
    out[key] = value;
  });
  out.skills_match_all = state.filters.skills_match_all;
  return out;
}

function hasActiveFilters() {
  const filters = activeFilters();
  delete filters.skills_match_all;
  return Object.keys(filters).length > 0;
}

const VIEWS = [
  { id: 'dashboard', label: 'Dashboard', icon: '\u25A6' },
  { id: 'candidates', label: 'Candidates', icon: '\u2630' },
  { id: 'upload', label: 'Upload CVs', icon: '\u2191' },
  { id: 'jobs', label: 'Job Descriptions', icon: '\u25A4' },
  { id: 'compare', label: 'Compare', icon: '\u21C4' },
  { id: 'analytics', label: 'Analytics', icon: '\u2197' },
  { id: 'duplicates', label: 'Duplicates', icon: '\u29C9' },
  { id: 'exports', label: 'Exports', icon: '\u2913' },
  { id: 'settings', label: 'Settings', icon: '\u2699' },
];

const TITLES = {
  dashboard: ['Dashboard', 'Screening overview for the selected job description'],
  candidates: ['Candidates', 'Search, filter and rank the candidate database'],
  upload: ['Upload CVs', 'Add CVs and cover letters and read them on this machine'],
  jobs: ['Job Descriptions', 'Add a role and extract its requirements'],
  compare: ['Compare', 'Put any number of candidates side by side'],
  analytics: ['Analytics', 'Distribution of the candidate pool'],
  duplicates: ['Duplicates', 'Review CVs that look like the same person'],
  exports: ['Exports', 'Generate and download Excel workbooks'],
  settings: ['Settings', 'The AI model, the model connection and the ATS scoring'],
};

/* -------------------------------------------------------------- bootstrap */

/* Retry a startup call a few times.

   The browser is often opened the instant the launcher starts, before uvicorn
   is listening. Without this, the first request fails, the failure is swallowed,
   and the page sits there claiming there is no job description when there is. */
async function withRetry(fn, label, attempts = 4, delay = 700) {
  for (let attempt = 1; attempt <= attempts; attempt += 1) {
    try {
      return await fn();
    } catch (err) {
      if (attempt === attempts) {
        toast(`Could not load ${label}. Is the server still starting? ${err.message}`, 'bad', 9000);
        throw err;
      }
      await new Promise((resolve) => setTimeout(resolve, delay * attempt));
    }
  }
  return undefined;
}

/* -------------------------------------------------- data loaders & routing */

async function refreshJobs() {
  const data = await API.get('/api/jobs');
  state.jobs = data.jobs || [];
  const selector = document.getElementById('job-selector');
  if (!selector) return;
  if (!state.jobs.length) {
    selector.innerHTML = '<span class="muted small">No job descriptions yet</span>';
    return;
  }
  const active = state.jobs.find((j) => j.is_active);
  if (active && !state.jobId) state.jobId = active.id;
  selector.innerHTML = `
    <select id="job-select">
      <option value="">— Select job —</option>
      ${state.jobs.map((j) => `<option value="${j.id}" ${j.id === state.jobId ? 'selected' : ''}>${esc(j.name)}</option>`).join('')}
    </select>`;
  document.getElementById('job-select').addEventListener('change', async (e) => {
    state.jobId = e.target.value ? Number(e.target.value) : null;
    handleRoute();
  });
}

async function refreshStatuses() {
  const data = await API.get('/api/system/statuses');
  state.statuses = data.statuses || [];
}

async function refreshLlmStatus() {
  try {
    const data = await API.get('/api/system/llm');
    state.llm = data;
    const el = document.getElementById('llm-status');
    if (!el) return;
    if (data.available && data.model_present === false) {
      el.innerHTML = `<div class="status-line"><span class="dot warn"></span>
        <span>${esc(data.model)} not downloaded</span></div>
        <a class="small" href="#settings" style="color:inherit">Download it in Settings</a>`;
    } else if (data.available) {
      el.innerHTML = `<div class="status-line"><span class="dot ok"></span><span>${esc(data.model || 'Model ready')}</span></div>`;
    } else {
      el.innerHTML = `<div class="status-line"><span class="dot bad"></span><span>Model offline</span></div>`;
    }
  } catch {
    const el = document.getElementById('llm-status');
    if (el) el.innerHTML = `<div class="status-line"><span class="dot"></span><span>Checking model…</span></div>`;
  }
}

function handleRoute() {
  const hash = (window.location.hash || '#dashboard').slice(1).split('/');
  const viewId = hash[0] || 'dashboard';
  state.view = viewId;

  closeDrawer();

  document.querySelectorAll('.nav-item').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.view === viewId);
  });

  const title = TITLES[viewId] || [viewId, ''];
  document.getElementById('page-title').textContent = title[0];
  document.getElementById('page-sub').textContent = title[1];

  const renderers = {
    dashboard: renderDashboard,
    candidates: renderCandidates,
    upload: renderUpload,
    jobs: renderJobs,
    compare: renderCompare,
    analytics: renderAnalytics,
    duplicates: renderDuplicates,
    exports: renderExports,
    settings: renderSettings,
  };

  const render = renderers[viewId];
  if (render) render().catch((err) => notify(err));
}

async function boot() {
  applyTheme(currentTheme());
  renderShell();
  await Promise.allSettled([
    withRetry(refreshJobs, 'job descriptions'),
    withRetry(refreshStatuses, 'candidate statuses'),
    refreshLlmStatus(),
  ]);
  window.addEventListener('hashchange', handleRoute);
  handleRoute();
  setInterval(refreshLlmStatus, 45000);
}

function renderShell() {
  document.getElementById('nav').innerHTML = VIEWS.map((view) => `
    <button class="nav-item" data-view="${view.id}">
      <span class="icon">${view.icon}</span><span>${esc(view.label)}</span>
      <span class="badge" id="badge-${view.id}" hidden></span>
    </button>`).join('');

  document.getElementById('nav').addEventListener('click', (event) => {
    const button = event.target.closest('.nav-item');
    if (!button) return;
    const target = button.dataset.view;
    if (window.location.hash === '#' + target) {
      state.filters = emptyFilters();
      state.page = 1;
      handleRoute();
    } else {
      state.filters = emptyFilters();
      state.page = 1;
      window.location.hash = target;
    }
  });

  const themeButton = document.getElementById('theme-toggle');
  if (themeButton) themeButton.addEventListener('click', toggleTheme);
}

/* ================================================================ DASHBOARD */

async function renderDashboard() {
  const content = document.getElementById('content');
  const data = await API.post('/api/dashboard', { filters: activeFilters(), job_id: state.jobId });
  const k = data.kpis;

  if (!k.total_candidates) {
    content.innerHTML = `<div class="card"><div class="card-body">${emptyState(
      'No candidates yet',
      'Go to Upload CVs, choose a folder of PDF, DOCX or TXT files, and process them. Everything runs on this machine.',
      '\u{1F4C1}',
    )}<div class="btn-row" style="justify-content:center;margin-top:6px">
      <a class="btn primary" href="#upload">Upload CVs</a></div></div></div>`;
    return;
  }

  const noJob = !state.jobId;
  content.innerHTML = `
    ${noJob ? `<div class="notice info">
      <strong>No job description selected.</strong> Candidates are stored but not scored.
      Add a job description to rank them by relevance.
      <a href="#jobs" style="margin-left:6px">Add one now</a>
    </div>` : ''}

    ${syncStrip()}

    <div class="grid kpi" style="margin-bottom:18px">
      ${kpiCard('Total Candidates', fmt.int(k.total_candidates), 'in the database')}
      ${kpiCard('Shortlisted', fmt.int(k.shortlisted), 'marked for follow-up', false, {
        href: 'candidates',
        go: 'View shortlisted candidates',
        filter: { shortlisted_only: true },
      })}
    </div>

    <div class="grid two">
      <div class="card"><div class="card-head"><h3>ATS Score Distribution</h3></div>
        <div class="card-body">${columnChart(data.charts.score_distribution, {
          useBandColors: true, emptyMessage: 'Select a job description and run scoring.' })}</div></div>

      <div class="card"><div class="card-head"><h3>Recommendation Split</h3></div>
        <div class="card-body">${donutChart(data.charts.recommendation_distribution, {
          useBandColors: true, centreLabel: 'scored', emptyMessage: 'No scores yet.' })}</div></div>

      <div class="card"><div class="card-head"><h3>Candidates by Experience</h3></div>
        <div class="card-body">${columnChart(data.charts.experience_distribution)}</div></div>

      <div class="card"><div class="card-head"><h3>Most Common Skills</h3></div>
        <div class="card-body">${barChart(data.charts.top_skills.slice(0, 10))}</div></div>
    </div>

    <div class="card">
      <div class="card-head"><h3>Top Candidates</h3><div class="spacer"></div>
        <a class="btn sm" href="#candidates">View all candidates</a></div>
      <div class="card-body tight">${topCandidatesTable(data.top_candidates)}</div>
    </div>

    <p class="small faint">${esc(data.disclaimer)}</p>`;

  wireKpiLinks();
  wireSyncStrip();

  content.querySelectorAll('tr[data-candidate]').forEach((row) => {
    row.addEventListener('click', () => openCandidate(Number(row.dataset.candidate)));
  });
}

function topCandidatesTable(rows) {
  if (!rows || !rows.length) {
    return emptyState('No ranked candidates', 'Select a job description and run scoring to rank the pool.', '\u{1F3AF}');
  }
  return `<div class="table-wrap"><table>
    <thead><tr>
      <th style="width:56px">Rank</th><th>Candidate</th><th>Current Role</th>
      <th class="num">Experience</th><th class="num">Score</th><th>Recommendation</th>
    </tr></thead><tbody>
      ${rows.map((row) => `<tr class="clickable" data-candidate="${row.id}">
        <td class="num cell-strong">${row.rank}</td>
        <td><div class="cell-strong">${esc(row.name)}</div>
            <div class="cell-sub">${esc(row.candidate_code)}</div></td>
        <td><div class="truncate">${esc(fmt.text(row.current_job_title))}</div>
            <div class="cell-sub truncate">${esc(fmt.text(row.current_company, ''))}</div></td>
        <td class="num">${fmt.years(row.total_experience_years)}</td>
        <td class="num">${scoreBadge(row.score)}</td>
        <td>${recommendationPill(row.recommendation)}</td>
      </tr>`).join('')}
    </tbody></table></div>`;
}

/* =================================================================== UPLOAD */

async function renderUpload() {
  const content = document.getElementById('content');
  const [jobsData, settings] = await Promise.all([
    API.get('/api/processing/jobs'),
    API.get('/api/system/settings'),
  ]);
  const latest = jobsData.latest;
  const uploadFolder = `${settings.storage.cv_directory}\\uploads`;

  const FILE_TYPES = '.pdf,.docx,.txt,.rtf,.md,.png,.jpg,.jpeg,.tif,.tiff,.bmp,.webp';

  content.innerHTML = `
    <div class="card">
      <div class="card-head"><h3>Add CVs and cover letters</h3></div>
      <div class="card-body">
        <p class="muted" style="margin-top:0">
          Pick any number of files, in any order and any mixture: CVs, cover letters, or both.
          Reading starts straight away. The CVs are read first, then each cover letter is
          attached to the candidate it belongs to &mdash; matched on its email, phone, name,
          filename, the name of the matching CV file, or wording it shares with one CV.
        </p>
        <div class="btn-row">
          <input type="file" id="file-input" multiple accept="${FILE_TYPES}" style="font-size:13px">
          <button class="btn primary" id="btn-upload">Upload and read</button>
        </div>
        <div id="upload-result" style="margin-top:12px"></div>
        <p class="small faint" style="margin:10px 0 0">
          Files are copied to <span class="mono">${esc(uploadFolder)}</span> on this machine and
          never leave it. Removing a candidate later deletes their files from there.
          Roughly ${esc(estimatePerCv())} per CV on this machine &mdash; reading carries on in the
          background, so you can close this page, or the application's own window, without
          losing it.
        </p>

        <details style="margin-top:14px">
          <summary class="small muted" style="cursor:pointer">
            One pair whose files share nothing &mdash; tie a cover letter to a CV by hand</summary>
          <p class="small muted" style="margin:10px 0 0">
            Use this when a letter carries no name, email or matching filename. The letter is
            then attached to this CV's candidate whatever it says.
          </p>
          <div class="btn-row" style="align-items:flex-end;flex-wrap:wrap;margin-top:8px">
            <label class="field" style="margin-bottom:0"><span>CV</span>
              <input type="file" id="pair-cv" accept="${FILE_TYPES}" style="font-size:13px"></label>
            <label class="field" style="margin-bottom:0"><span>Cover letter</span>
              <input type="file" id="pair-letter" accept="${FILE_TYPES}" style="font-size:13px"></label>
            <button class="btn" id="btn-upload-pair">Upload this pair</button>
          </div>
          <div id="pair-result" style="margin-top:12px"></div>
        </details>
      </div>
    </div>

    ${watchPanelHtml()}

    <div class="card" id="job-card">
      <div class="card-head"><h3>Processing</h3><div class="spacer"></div>
        <span id="job-actions"></span></div>
      <div class="card-body" id="job-body">${latest ? loading() : emptyState(
        'Nothing processed yet', 'Add some files above and reading starts by itself.', '⏳')}</div>
    </div>`;

  wireWatchPanel();
  document.getElementById('btn-upload').addEventListener('click', doUpload);
  document.getElementById('btn-upload-pair').addEventListener('click', doUploadPair);

  if (latest) {
    state.activeJobRun = latest.job_id;
    await pollJob(latest.job_id);
    if (latest.status === 'running' || latest.status === 'queued') startPolling(latest.job_id);
  }
}

function estimatePerCv() {
  // Honest guidance rather than a promise; real speed depends on the model.
  const model = (state.llm && state.llm.model) || '';
  if (/30b|32b|70b/i.test(model)) return '1 to 6 minutes';
  if (/14b/i.test(model)) return '2 to 10 minutes on a CPU';
  return '1 to 5 minutes';
}

/* Any mixture of CVs and letters, in any order: copying them in starts the run,
   and the pairing is worked out as the files are read. */
async function doUpload() {
  const input = document.getElementById('file-input');
  const host = document.getElementById('upload-result');
  const button = document.getElementById('btn-upload');
  if (!input.files.length) { toast('Choose some files first.', 'warn'); return; }

  const form = new FormData();
  Array.from(input.files).forEach((file) => form.append('files', file));
  button.disabled = true;
  host.innerHTML = loading(`Copying ${input.files.length} file(s)…`);

  try {
    const result = await API.request('/api/processing/upload', { method: 'POST', body: form });
    host.innerHTML = `<div class="notice ${result.saved_count ? 'ok' : 'warn'}">
      ${esc(result.message)}
      ${result.rejected.length ? `<ul class="small" style="margin:8px 0 0;padding-left:18px">
        ${result.rejected.map((r) => `<li>${esc(r.filename)}: ${esc(r.reason)}</li>`).join('')}</ul>` : ''}
      ${result.saved_count ? `<div class="small muted" style="margin-top:4px">
        Progress is below. Files are read one after another, so a big pile takes a while.</div>` : ''}
    </div>`;
    if (result.job_id) {
      input.value = '';
      state.activeJobRun = result.job_id;
      await pollJob(result.job_id);
      startPolling(result.job_id);
      document.getElementById('job-card').scrollIntoView({ behavior: 'smooth' });
    }
  } catch (err) {
    host.innerHTML = `<div class="notice bad">${esc(err.message)}</div>`;
  } finally {
    button.disabled = false;
  }
}

/* One person's CV and letter, kept together: the letter is attached to this
   CV's candidate rather than matched by name. */
async function doUploadPair() {
  const cvInput = document.getElementById('pair-cv');
  const letterInput = document.getElementById('pair-letter');
  const host = document.getElementById('pair-result');
  const button = document.getElementById('btn-upload-pair');
  if (!cvInput.files.length) { toast('Choose the CV first.', 'warn'); return; }

  const form = new FormData();
  form.append('cv', cvInput.files[0]);
  if (letterInput.files.length) form.append('cover_letter', letterInput.files[0]);

  button.disabled = true;
  host.innerHTML = loading('Copying the files…');
  try {
    const result = await API.request('/api/processing/upload-pair', { method: 'POST', body: form });
    host.innerHTML = `<div class="notice ok">${esc(result.message)}
      <div class="small muted" style="margin-top:4px">Progress is below. A CV takes several minutes on a CPU,
        and files are read one after another.</div></div>`;
    cvInput.value = '';
    letterInput.value = '';
    state.activeJobRun = result.job_id;
    await pollJob(result.job_id);
    startPolling(result.job_id);
  } catch (err) {
    host.innerHTML = `<div class="notice bad">${esc(err.message)}</div>`;
  } finally {
    button.disabled = false;
  }
}

function startPolling(jobId) {
  if (state.pollHandle) clearInterval(state.pollHandle);
  state.pollHandle = setInterval(async () => {
    try {
      const done = await pollJob(jobId);
      if (done) { clearInterval(state.pollHandle); state.pollHandle = null; }
    } catch {
      clearInterval(state.pollHandle);
      state.pollHandle = null;
    }
  }, 3000);
}

async function pollJob(jobId) {
  const job = await API.get(`/api/processing/jobs/${jobId}?include_entries=true`);
  const body = document.getElementById('job-body');
  const actions = document.getElementById('job-actions');
  if (!body) return true;

  const finished = job.status === 'completed' || job.status === 'cancelled';
  const statusPill = {
    running: 'info', queued: 'info', completed: 'ok', cancelled: 'warn',
  }[job.status] || '';

  body.innerHTML = `
    <div class="btn-row" style="margin-bottom:12px">
      <span class="pill ${statusPill}">${esc(job.status)}</span>
      <span class="muted small">Job ${job.job_id}</span>
      <span class="muted small">${esc(job.directory || '')}</span>
      <span class="muted small">Model: ${esc(job.model || 'unknown')}</span>
    </div>

    ${job.error ? `<div class="notice warn" style="margin-bottom:12px">${esc(job.error)}</div>` : ''}

    <div class="progress ${finished && !job.failed ? 'success' : ''}" style="margin-bottom:8px">
      <div style="width:${job.percent}%"></div></div>

    <div class="btn-row small" style="margin-bottom:14px">
      <span><strong>${job.processed}</strong> / ${job.total} processed</span>
      <span class="pill ok">${job.successful} successful</span>
      ${job.failed ? `<span class="pill bad">${job.failed} failed</span>` : ''}
      ${job.skipped ? `<span class="pill">${job.skipped} already known</span>` : ''}
      <span class="muted">${job.remaining} remaining</span>
      ${job.elapsed_seconds !== null ? `<span class="muted">elapsed ${fmt.duration(job.elapsed_seconds)}</span>` : ''}
      ${job.eta_seconds !== null && !finished ? `<span class="muted">about ${fmt.duration(job.eta_seconds)} left</span>` : ''}
    </div>

    ${job.current_file ? `<p class="small muted">Working on ${esc(job.current_file)}</p>` : ''}

    ${job.failures && job.failures.length ? `
      <div class="notice bad"><strong>${job.failures.length} CV(s) failed.</strong>
        The rest of the batch continued.
        <div class="table-wrap scroll-list" style="margin-top:9px">
          <table><thead><tr><th>File</th><th>Stage</th><th>Reason</th></tr></thead><tbody>
            ${job.failures.map((f) => `<tr><td>${esc(f.filename)}</td>
              <td><span class="pill">${esc(f.stage || '—')}</span></td>
              <td class="small">${esc(f.error || '')}</td></tr>`).join('')}
          </tbody></table></div></div>` : ''}

    ${job.entries ? processingLogTable(job.entries) : ''}`;

  if (actions) {
    // A cancelled or paused job can be resumed: its unprocessed files are retried too.
    const unprocessed = job.status === 'cancelled' ? job.remaining : 0;
    const retryLabel = [
      job.failed ? `${job.failed} failed` : '',
      unprocessed ? `${unprocessed} not processed` : '',
    ].filter(Boolean).join(' and ');
    actions.innerHTML = `
      ${!finished ? `<button class="btn sm" id="btn-cancel">Cancel</button>` : ''}
      ${retryLabel ? `<button class="btn sm" id="btn-retry">Retry ${retryLabel}</button>` : ''}
      ${finished && job.successful ? `<a class="btn sm primary" href="#candidates">View candidates</a>` : ''}`;

    const cancel = document.getElementById('btn-cancel');
    if (cancel) cancel.addEventListener('click', async () => {
      try { const r = await API.post(`/api/processing/jobs/${jobId}/cancel`); toast(r.message, 'warn'); }
      catch (err) { notify(err); }
    });

    const retry = document.getElementById('btn-retry');
    if (retry) retry.addEventListener('click', async () => {
      retry.disabled = true;
      try {
        const r = await API.post(`/api/processing/jobs/${jobId}/retry`);
        toast(`Retrying ${r.retried} file(s).`, 'ok');
        startPolling(jobId);
      } catch (err) { notify(err); retry.disabled = false; }
    });
  }

  return finished;
}

function processingLogTable(entries) {
  if (!entries.length) return '';
  const pill = {
    success: 'ok', cover_letter: 'ok', failed: 'bad', skipped: '', processing: 'info', pending: '', cancelled: 'warn',
  };
  return `<div class="section-title">Processing log</div>
    <div class="table-wrap scroll-list"><table>
      <thead><tr><th>File</th><th>Status</th><th>Candidate</th><th class="num">Time</th><th>Detail</th></tr></thead>
      <tbody>${entries.map((entry) => `<tr>
        <td class="truncate">${esc(entry.filename)}</td>
        <td><span class="pill ${pill[entry.status] || ''}">${esc(entry.status)}</span></td>
        <td class="mono small">${esc(entry.candidate_code || '—')}</td>
        <td class="num small">${entry.duration_ms ? `${(entry.duration_ms / 1000).toFixed(1)}s` : '—'}</td>
        <td class="small muted truncate">${esc(entry.error || '')}</td>
      </tr>`).join('')}</tbody></table></div>`;
}

document.addEventListener('DOMContentLoaded', boot);
