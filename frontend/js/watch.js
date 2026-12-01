/* Folder auto-sync: the management panel on the Upload page and the compact
   status strip shown on the dashboard. */

/* ------------------------------------------------------------ status strip */

/* Placeholder the dashboard renders; filled in by wireSyncStrip. */
function syncStrip() {
  return '<div id="sync-strip"></div>';
}

async function wireSyncStrip() {
  const host = document.getElementById('sync-strip');
  if (!host) return;

  let data;
  try {
    data = await API.get('/api/watch');
  } catch {
    return; // the strip is informational; never block the page on it
  }

  state.watch = data;
  const active = data.folders.filter((f) => f.enabled);

  if (!active.length) {
    host.innerHTML = `<div class="sync-strip">
      <span class="pulse off"></span>
      <span class="small muted">Auto-sync is off. CVs are read when you add them on the Upload page.</span>
      <div class="spacer" style="flex:1"></div>
      <a class="btn sm" href="#upload">Set up auto-sync</a>
    </div>`;
    return;
  }

  const job = data.active_job;
  const busy = job && (job.status === 'running' || job.status === 'queued');

  host.innerHTML = `<div class="sync-strip">
    <span class="pulse ${data.running ? 'live' : 'off'}"></span>
    <span class="small"><strong>Auto-sync ${data.running ? 'on' : 'paused'}</strong>
      &middot; watching ${active.length} folder${active.length === 1 ? '' : 's'}</span>
    ${busy ? `<span class="pill info">processing ${job.processed}/${job.total}</span>` : ''}
    <span class="small muted">${data.last_poll_at
      ? `last checked ${fmt.dateTime(data.last_poll_at)}`
      : 'not checked yet'}</span>
    <div class="spacer" style="flex:1"></div>
    <button class="btn sm" id="sync-now">Check now</button>
    <a class="btn sm ghost" href="#upload">Manage</a>
  </div>`;

  document.getElementById('sync-now').addEventListener('click', async (event) => {
    event.target.disabled = true;
    event.target.textContent = 'Checking\u2026';
    try {
      const result = await API.post('/api/watch/poll');
      toast(result.message, result.queued ? 'ok' : '');
      wireSyncStrip();
    } catch (err) {
      notify(err);
      event.target.disabled = false;
      event.target.textContent = 'Check now';
    }
  });
}

/* ------------------------------------------------------- management panel */

function watchPanelHtml() {
  return `<div class="card">
    <div class="card-head"><h3>Auto-sync a folder</h3><div class="spacer"></div>
      <span class="small muted">New CVs are processed as they arrive</span></div>
    <div class="card-body">
      <p class="muted" style="margin-top:0">
        Watch a folder and the application checks it on a timer. When a CV it has not
        seen before appears, the local model runs on that file alone and the dashboard
        updates. An unchanged folder never wakes the model.
      </p>
      <div class="btn-row" style="align-items:flex-end">
        <label class="field" style="flex:1;min-width:270px;margin-bottom:0">
          <span>Folder to watch</span>
          <input type="text" id="watch-dir" placeholder="C:\\Users\\you\\Documents\\Incoming CVs">
        </label>
        <label class="field" style="width:135px;margin-bottom:0">
          <span>Check every</span>
          <select id="watch-interval">
            <option value="30">30 seconds</option>
            <option value="60" selected>1 minute</option>
            <option value="300">5 minutes</option>
            <option value="900">15 minutes</option>
            <option value="3600">1 hour</option>
          </select>
        </label>
        <button class="btn primary" id="btn-watch">Start watching</button>
      </div>
      <div class="btn-row" style="margin-top:10px">
        <label class="inline-check"><input type="checkbox" id="watch-recursive" checked>
          Include subfolders</label>
        <label class="inline-check"><input type="checkbox" id="watch-autoscore" checked>
          Score new candidates automatically</label>
        <label class="inline-check"><input type="checkbox" id="watch-seed" checked>
          Ignore files already in the folder</label>
      </div>
      <div id="watch-result" style="margin-top:12px"></div>
      <div id="watch-list" style="margin-top:14px"></div>
    </div>
  </div>`;
}

function wireWatchPanel() {
  const button = document.getElementById('btn-watch');
  if (button) button.addEventListener('click', startWatching);
  renderWatchList();
}

async function startWatching() {
  const path = document.getElementById('watch-dir').value.trim();
  const host = document.getElementById('watch-result');
  const button = document.getElementById('btn-watch');

  if (!path) { toast('Enter the folder to watch.', 'warn'); return; }

  button.disabled = true;
  host.innerHTML = loading('Setting up the watch\u2026');
  try {
    const result = await API.post('/api/watch/folders', {
      path,
      recursive: document.getElementById('watch-recursive').checked,
      interval_seconds: Number(document.getElementById('watch-interval').value),
      auto_score: document.getElementById('watch-autoscore').checked,
      seed_existing: document.getElementById('watch-seed').checked,
    });
    host.innerHTML = `<div class="notice ok">${esc(result.message)}</div>`;
    document.getElementById('watch-dir').value = '';
    renderWatchList();
  } catch (err) {
    host.innerHTML = `<div class="notice bad">${esc(err.message)}</div>`;
  } finally {
    button.disabled = false;
  }
}

async function renderWatchList() {
  const host = document.getElementById('watch-list');
  if (!host) return;

  let data;
  try {
    data = await API.get('/api/watch');
  } catch (err) {
    host.innerHTML = `<div class="notice bad">${esc(err.message)}</div>`;
    return;
  }

  if (!data.folders.length) {
    host.innerHTML = '<p class="small faint mb0">No folders are being watched yet.</p>';
    return;
  }

  host.innerHTML = `
    <div class="btn-row" style="margin-bottom:9px">
      <span class="pulse ${data.running ? 'live' : 'off'}"></span>
      <span class="small"><strong>${data.running ? 'Watching' : 'Paused'}</strong></span>
      <span class="small muted">${data.polls} check${data.polls === 1 ? '' : 's'} so far,
        ${data.files_queued_total} file(s) picked up</span>
      <div class="spacer" style="flex:1"></div>
      <button class="btn sm" id="watch-poll">Check now</button>
      <button class="btn sm ghost" id="watch-toggle-all">${data.running ? 'Pause all' : 'Resume all'}</button>
    </div>
    <div class="table-wrap"><table>
      <thead><tr><th>Folder</th><th>Every</th><th class="num">Files seen</th>
        <th class="num">Picked up</th><th>Last checked</th><th></th></tr></thead>
      <tbody>${data.folders.map((f) => `<tr>
        <td><div class="mono small" style="word-break:break-all">${esc(f.path)}</div>
          ${f.last_error ? `<div class="cell-sub" style="color:var(--danger)">${esc(f.last_error)}</div>` : ''}
          ${f.auto_score ? '<span class="pill ok" style="margin-top:3px">auto-score</span>' : ''}
          ${f.recursive ? '<span class="pill" style="margin-top:3px">subfolders</span>' : ''}</td>
        <td class="small">${fmt.duration(f.interval_seconds)}</td>
        <td class="num">${fmt.int(f.files_seen)}</td>
        <td class="num">${fmt.int(f.files_queued)}</td>
        <td class="small muted">${f.last_scanned_at ? fmt.dateTime(f.last_scanned_at) : 'not yet'}</td>
        <td class="nowrap">
          <button class="btn sm" data-watch-toggle="${f.id}" data-enabled="${f.enabled}">
            ${f.enabled ? 'Pause' : 'Resume'}</button>
          <button class="btn sm ghost" data-watch-remove="${f.id}">Remove</button>
        </td></tr>`).join('')}</tbody></table></div>`;

  document.getElementById('watch-poll').addEventListener('click', async (event) => {
    event.target.disabled = true;
    event.target.textContent = 'Checking\u2026';
    try {
      const result = await API.post('/api/watch/poll');
      toast(result.message, result.queued ? 'ok' : '');
      if (result.job_id) {
        state.activeJobRun = result.job_id;
        startPolling(result.job_id);
      }
      renderWatchList();
    } catch (err) {
      notify(err);
      event.target.disabled = false;
      event.target.textContent = 'Check now';
    }
  });

  document.getElementById('watch-toggle-all').addEventListener('click', async (event) => {
    event.target.disabled = true;
    try {
      await API.post(data.running ? '/api/watch/stop' : '/api/watch/start');
      renderWatchList();
    } catch (err) { notify(err); event.target.disabled = false; }
  });

  host.querySelectorAll('[data-watch-toggle]').forEach((button) => {
    button.addEventListener('click', async () => {
      const enabled = button.dataset.enabled !== 'true';
      try {
        const result = await API.post(
          `/api/watch/folders/${button.dataset.watchToggle}/enabled?enabled=${enabled}`
        );
        toast(result.message, 'ok');
        renderWatchList();
      } catch (err) { notify(err); }
    });
  });

  host.querySelectorAll('[data-watch-remove]').forEach((button) => {
    button.addEventListener('click', async () => {
      if (!window.confirm('Stop watching this folder? Candidates already processed are kept.')) return;
      try {
        const result = await API.del(`/api/watch/folders/${button.dataset.watchRemove}`);
        toast(result.message, 'ok');
        renderWatchList();
      } catch (err) { notify(err); }
    });
  });
}
