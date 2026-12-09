/* Settings: the model, the scoring weights, OCR, and the advanced pane,
   plus model downloads and shutting the application down.

   Each card is rendered as markup and then wired with addEventListener. */

async function renderSettings() {
  const content = document.getElementById('content');
  const [settings, llm, ocr, models] = await Promise.all([
    API.get('/api/system/settings'),
    API.get('/api/system/llm'),
    API.get('/api/system/ocr'),
    API.get('/api/system/models'),
  ]);

  content.innerHTML = `
    ${modelCard(models)}
    ${llmCard(settings, llm)}
    ${scoringCard(settings)}
    ${advancedCard(settings, ocr)}`;

  wireModelTiers();
  wireSettingsForms();
}

/* Two models, both top tier. Anything smaller read CVs badly enough that
   offering it only invited a wrong shortlist. */
function modelCard(models) {
  const dots = (n) => `<span class="dots">${'●'.repeat(n)}<span class="off">${'●'.repeat(5 - n)}</span></span>`;
  const rows = models.models || [];

  return `<div class="card">
    <div class="card-head"><h3>AI model</h3>
      <div class="spacer"></div>
      <span class="small muted">currently using <span class="mono">${esc(models.current_model)}</span></span>
    </div>
    <div class="card-body">
      <p class="muted" style="margin-top:0">
        Two models are offered, both chosen for how carefully they read a CV. The larger one
        is the more accurate; the lighter one needs about half the memory and download.
      </p>
      ${!models.current_is_offered ? `<div class="notice warn" style="margin-bottom:12px">
        <strong>${esc(models.current_model)}</strong> is not one of the two models this
        application is tuned for. It misses roles, mis-sorts skills and invents experience
        figures more often. Download one below, then reprocess the CVs that matter.</div>` : ''}

      <div class="model-grid">
        ${rows.map((m) => `<div class="model-cell ${m.in_use ? 'active' : ''}">
          <div class="model-head">
            <span class="model-name">${esc(m.family)}</span>
            ${m.in_use && m.installed ? '<span class="pill ok">in use</span>'
              : m.in_use ? '<span class="pill warn">chosen, not downloaded yet</span>'
              : m.recommended ? '<span class="pill">best fit for this PC</span>' : ''}
          </div>
          <div class="cell-sub mono">${esc(m.id)}</div>
          <div class="tier-meta">
            <span class="pill">accuracy ${dots(m.quality)}</span>
            <span class="pill">${m.size_gb} GB download</span>
            ${m.installed ? '<span class="pill ok">downloaded</span>' : ''}
          </div>
          <p class="small muted" style="margin:8px 0 0">${esc(m.notes)}</p>
          <div class="small" style="margin-top:8px">${m.installed ? ''
            : m.fits_memory && m.can_download
              ? `Fits this PC${m.speed && m.speed !== 'n/a' ? `, ${esc(m.speed)} per CV` : ''}.`
              : [m.memory_note, m.disk_note].filter(Boolean)
                  .map((note) => `<div style="color:var(--danger)">${esc(note)}</div>`).join('')}</div>
          <div class="btn-row" style="margin-top:10px">${modelAction(m)}</div>
        </div>`).join('')}
      </div>

      <div id="pull-status" style="margin-top:12px"></div>
      <div id="tier-result" style="margin-top:12px"></div>
      <p class="small faint" style="margin-bottom:0">${esc(models.note)}</p>
    </div></div>`;
}

function wireModelTiers() {
  document.querySelectorAll('[data-pull]').forEach((button) => {
    button.addEventListener('click', async () => {
      const model = button.dataset.pull;
      if (button.dataset.warn && !window.confirm(button.dataset.warn)) return;
      button.disabled = true;
      button.textContent = 'Starting download…';
      pullFailures.delete(model);
      try {
        await API.post('/api/system/models/pull', { model, use_when_done: button.dataset.use === '1' });
        // Tracked now, so a download that finishes before the first poll is still noticed.
        pullsInFlight.add(model);
        watchModelPulls();
      } catch (err) {
        pullFailures.set(model, err.message);
        renderPullStatus([]);
      }
    });
  });

  document.querySelectorAll('[data-use-model]').forEach((button) => {
    button.addEventListener('click', async () => {
      button.disabled = true;
      try {
        const result = await API.post('/api/system/models/use', { model: button.dataset.useModel });
        toast(result.message, 'ok', 9000);
        await refreshLlmStatus();
        renderSettings();
      } catch (err) { notify(err); button.disabled = false; }
    });
  });

  // A download started earlier keeps running on the server; show it again.
  watchModelPulls();
}

/* In use, Use, or Download and use. Only a full disk blocks a download: a model
   bigger than this PC's memory can still be downloaded once the warning is accepted. */
/* Stopping is deliberate: the application otherwise keeps working in the
   background, which is the point of it. A run in progress is named before
   anything is stopped. */
function wireShutdown() {
  const button = document.getElementById('btn-shutdown');
  if (!button) return;
  const host = document.getElementById('shutdown-result');

  const stop = async (force) => {
    const response = await API.post('/api/system/shutdown', { confirm: true, force });
    host.innerHTML = `<div class="notice ok">${esc(response.message)}</div>`;
    button.disabled = true;
  };

  button.addEventListener('click', async () => {
    const yes = await askToConfirm({
      title: 'Stop Local ATS?',
      body: 'The application stops completely and this page stops working. Everything read so '
        + 'far is kept.<br><br>Start the program again to carry on; a CV that was being read '
        + 'at that moment goes back in the queue.',
      confirmLabel: 'Stop it',
    });
    if (!yes) return;

    try {
      await stop(false);
    } catch (err) {
      // 409: CVs are being read right now.
      const anyway = await askToConfirm({
        title: 'CVs are being read',
        body: `${esc(err.message)}<br><br>Stop anyway?`,
        confirmLabel: 'Stop anyway',
      });
      if (!anyway) return;
      try { await stop(true); } catch (fatal) { notify(fatal); }
    }
  });
}

function modelAction(m) {
  // Chosen but never downloaded is the state after a model is deleted from the
  // model server: it still needs its download button, not an "in use" label.
  if (m.installed && m.in_use) {
    return '<span class="small muted">In use for every CV read from now on.</span>';
  }
  if (m.installed) return `<button class="btn sm primary" data-use-model="${esc(m.id)}">Use this model</button>`;
  if (!m.can_download) {
    // Free disk is the one thing that makes a download impossible.
    return `<button class="btn sm" disabled title="${esc(m.disk_note || '')}">
      Needs about ${(m.size_gb + 2).toFixed(1)} GB of free disk</button>`;
  }
  const label = m.fits_memory ? `Download and use (${m.size_gb} GB)` : `Download anyway (${m.size_gb} GB)`;
  const warning = m.fits_memory ? '' : `${m.memory_note} It may not run on this PC, or will be very slow. Download it anyway?`;
  return `<button class="btn sm ${m.recommended ? 'primary' : ''}" data-pull="${esc(m.id)}" data-use="1"
    data-label="${esc(label)}" ${warning ? `data-warn="${esc(warning)}"` : ''}
    ${m.can_download ? '' : 'disabled data-blocked="1"'}
    title="${esc(m.can_download ? (warning || 'Downloads from the Ollama registry, then switches to it') : m.disk_note)}"
    >${esc(label)}</button>`;
}

/* Downloads run on the server, so they survive leaving this page. While the
   page is open it polls their progress. */
let pullTimer = null;
let pullsInFlight = new Set();
const pullFailures = new Map();

function watchModelPulls() {
  if (pullTimer) return;
  const stop = () => { clearInterval(pullTimer); pullTimer = null; };

  const tick = async () => {
    if (!document.getElementById('pull-status')) { stop(); return; }
    let pulls;
    try {
      ({ pulls } = await API.get('/api/system/models/pull'));
    } catch (err) {
      return;  // try again on the next tick
    }

    const running = pulls.filter((p) => p.state === 'running');
    const finished = pulls.filter((p) => pullsInFlight.has(p.model) && p.state !== 'running');
    pullsInFlight = new Set(running.map((p) => p.model));
    finished.filter((p) => p.state === 'error').forEach((p) => pullFailures.set(p.model, p.error));

    const installed = finished.filter((p) => p.state === 'success');
    if (installed.length) {
      installed.forEach((p) => toast(p.in_use
        ? `${p.model} is installed and now in use.`
        : `${p.model} is installed. ${p.status === 'Installed' ? 'Choose it above to start using it.' : p.status}`,
        'ok', 9000));
      stop();
      await refreshLlmStatus();
      renderSettings();
      return;
    }
    renderPullStatus(running);
    if (!running.length) stop();
  };

  pullTimer = setInterval(tick, 1500);
  tick();
}

function renderPullStatus(running) {
  const host = document.getElementById('pull-status');
  if (!host) return;
  // Restores a button whose download finished or failed, not only disables busy ones.
  document.querySelectorAll('[data-pull]').forEach((button) => {
    const busy = pullsInFlight.has(button.dataset.pull);
    button.disabled = busy || button.dataset.blocked === '1';
    button.textContent = busy ? 'Downloading…' : button.dataset.label;
  });
  host.innerHTML = running.map((pull) => `<div class="notice" style="margin-bottom:8px">
      <div><strong>${esc(pull.model)}</strong> &middot; ${esc(pull.status)}
        ${pull.total ? `<span class="small muted">${fmt.bytes(pull.completed)} of ${fmt.bytes(pull.total)}
          (${pull.percent}%)</span>` : ''}</div>
      <div class="progress" style="margin-top:7px"><div style="width:${pull.percent || 0}%"></div></div>
      <div class="small faint" style="margin-top:5px">The download continues if you leave this page.</div>
    </div>`).join('')
    + [...pullFailures].map(([model, error]) => `<div class="notice bad" style="margin-bottom:8px">
      Download of <strong>${esc(model)}</strong> failed: ${esc(error)}</div>`).join('');
}

function llmCard(settings, llm) {
  const l = settings.llm;
  return `<div class="card">
    <div class="card-head"><h3>Local model</h3><div class="spacer"></div>
      <span class="pill ${llm.available && llm.model_present ? 'ok' : llm.available ? 'warn' : 'bad'}">
        ${esc(llm.detail)}</span></div>
    <div class="card-body">
      <div class="filter-panel">
        <label class="field"><span>Provider</span>
          <select id="s-provider">${['ollama', 'lmstudio', 'vllm', 'llamacpp', 'openai-compatible']
            .map((p) => `<option value="${p}" ${l.provider === p ? 'selected' : ''}>${p}</option>`).join('')}
          </select></label>

        <label class="field"><span>Base URL <span class="help">OpenAI-compatible endpoint</span></span>
          <input type="text" id="s-base-url" value="${esc(l.base_url)}"></label>

        <label class="field"><span>Model</span>
          <input type="text" id="s-model" list="dl-models" value="${esc(l.model)}">
          <datalist id="dl-models">${(llm.installed_models || [])
            .map((m) => `<option value="${esc(m.name)}">${esc(m.name)} (${m.size_gb} GB)</option>`).join('')}
          </datalist></label>

        <label class="field"><span>Temperature <span class="help">0 for extraction</span></span>
          <input type="number" id="s-temperature" step="0.05" min="0" max="2" value="${l.temperature}"></label>

        <label class="field"><span>Context length <span class="help">tokens</span></span>
          <input type="number" id="s-context" step="1024" value="${l.context_length}"></label>

        <label class="field"><span>Max output tokens</span>
          <input type="number" id="s-max-output" step="256" value="${l.max_output_tokens}"></label>

        <label class="field"><span>Timeout <span class="help">seconds per request</span></span>
          <input type="number" id="s-timeout" step="10" value="${l.timeout_seconds}"></label>

        <label class="field"><span>Retries on invalid output</span>
          <input type="number" id="s-retries" min="0" max="5" value="${l.max_retries}"></label>

        <label class="field"><span>Max CV characters sent</span>
          <input type="number" id="s-max-chars" step="1000" value="${l.max_input_chars}"></label>
      </div>

      <div class="btn-row">
        <label class="inline-check"><input type="checkbox" id="s-json-schema"
          ${l.use_json_schema ? 'checked' : ''}> Constrain output to the JSON schema</label>
        <label class="inline-check"><input type="checkbox" id="s-strip-think"
          ${l.strip_thinking_tags ? 'checked' : ''}> Strip reasoning blocks</label>
        <div class="spacer" style="flex:1"></div>
        <button class="btn" id="btn-test-llm">Test connection</button>
        <button class="btn primary" data-save="llm">Save model settings</button>
      </div>
      <div id="llm-test-result" style="margin-top:10px"></div>

      ${llm.models_available && llm.models_available.length ? `<p class="small muted" style="margin-bottom:0">
        Loaded on the server: ${llm.models_available.map((m) => `<span class="tag">${esc(m)}</span>`).join('')}</p>` : ''}
    </div></div>`;
}

function scoringCard(settings) {
  const w = settings.ats.weights;
  const t = settings.ats.thresholds;
  const total = Object.values(w).reduce((sum, value) => sum + value, 0);

  return `<div class="card">
    <div class="card-head"><h3>ATS scoring</h3><div class="spacer"></div>
      <span class="pill ${Math.abs(total - 100) < 0.01 ? 'ok' : 'warn'}"
        id="weight-total">Weights total ${total.toFixed(0)}</span></div>
    <div class="card-body">
      <p class="muted" style="margin-top:0">
        Changing these recalculates every score from stored data. No CV is re-read and the
        model is not called.
      </p>
      <div class="filter-panel">
        ${Object.entries(w).map(([key, value]) => `<label class="field">
          <span>${esc(key.charAt(0).toUpperCase() + key.slice(1))} weight</span>
          <input type="number" class="weight-input" id="w-${key}" min="0" max="100" step="1" value="${value}">
        </label>`).join('')}
      </div>

      <div class="section-title">Recommendation thresholds</div>
      <div class="filter-panel">
        <label class="field"><span>Strong Match at or above</span>
          <input type="number" id="t-strong" min="0" max="100" value="${t.strong_match}"></label>
        <label class="field"><span>Recommended at or above</span>
          <input type="number" id="t-recommended" min="0" max="100" value="${t.recommended}"></label>
        <label class="field"><span>Consider at or above</span>
          <input type="number" id="t-consider" min="0" max="100" value="${t.consider}"></label>
        <label class="field"><span>Preferred skill credit
          <span class="help">fraction of a required skill</span></span>
          <input type="number" id="s-pref-credit" min="0" max="1" step="0.05"
            value="${settings.ats.preferred_skill_credit}"></label>
      </div>

      <div class="btn-row">
        <button class="btn primary" data-save="ats">Save and recalculate all scores</button>
      </div>
      <p class="small faint" style="margin-bottom:0">
        Scoring uses only skills, experience, seniority, education, industry and certifications.
        No protected characteristic is read, stored as a scoring input, or available to weight.
      </p>
    </div></div>`;
}

/* Folders, OCR and batch behaviour. Collapsed: these are set once on install
   and a recruiter should meet the model and the scoring first. */
function advancedCard(settings, ocr) {
  const s = settings.storage;
  const p = settings.processing;
  return `<div class="card">
    <div class="card-head"><h3>Advanced</h3><div class="spacer"></div>
      <span class="small muted">folders, OCR and batch processing</span></div>
    <div class="card-body">
      <details>
      <summary class="small muted" style="cursor:pointer;margin-bottom:12px">
        Show the folders CVs are read from, the OCR engine and the batch settings</summary>
      <div class="filter-panel">
        <label class="field"><span>Database file</span>
          <input type="text" id="s-db" value="${esc(s.database_path)}"></label>
        <label class="field"><span>CV directory</span>
          <input type="text" id="s-cvdir" value="${esc(s.cv_directory)}"></label>
        <label class="field"><span>Export directory</span>
          <input type="text" id="s-exportdir" value="${esc(s.export_directory)}"></label>
        <label class="field"><span>Retention <span class="help">days, 0 = keep forever</span></span>
          <input type="number" id="s-retention" min="0" value="${s.retention_days}"></label>
        <label class="field"><span>Concurrent CVs
          <span class="help">1 is fastest on CPU-only machines</span></span>
          <input type="number" id="s-concurrency" min="1" max="8" value="${p.concurrency}"></label>
        <label class="field"><span>Retries per failed CV</span>
          <input type="number" id="s-retry-count" min="0" max="5" value="${p.retry_count}"></label>
        <label class="field"><span>Maximum file size <span class="help">MB</span></span>
          <input type="number" id="s-max-mb" min="1" max="200" value="${p.max_file_mb}"></label>
        <label class="field"><span>Duplicate threshold <span class="help">percent</span></span>
          <input type="number" id="s-dupe" min="50" max="100" value="${p.duplicate_similarity_threshold}"></label>
        <label class="field"><span>OCR engine</span>
          <select id="s-ocr-engine">
            <option value="tesseract" ${settings.ocr.engine === 'tesseract' ? 'selected' : ''}>Tesseract</option>
            <option value="paddleocr" ${settings.ocr.engine === 'paddleocr' ? 'selected' : ''}>PaddleOCR</option>
            <option value="windows" ${settings.ocr.engine === 'windows' ? 'selected' : ''}>Windows built-in</option>
          </select></label>
      </div>

      <div class="btn-row">
        <label class="inline-check"><input type="checkbox" id="s-ocr-enabled"
          ${settings.ocr.enabled ? 'checked' : ''}> Run OCR on scanned PDFs</label>
        <label class="inline-check"><input type="checkbox" id="s-gen-summary"
          ${p.generate_summary ? 'checked' : ''}> Generate an AI summary per candidate</label>
        <div class="spacer" style="flex:1"></div>
        <button class="btn primary" data-save="storage">Save</button>
      </div>

      <div class="notice ${ocr.any_available ? 'ok' : 'warn'}" style="margin-top:12px">
        ${ocr.any_available
          ? `OCR is available (Tesseract: ${ocr.tesseract_available ? 'yes' : 'no'}, PaddleOCR: ${ocr.paddleocr_available ? 'yes' : 'no'}, Windows built-in: ${ocr.windows_available ? 'yes' : 'no'}). The first one installed is used; Windows' own OCR needs no install.`
          : `No OCR engine is installed, so scanned PDFs cannot be read. ${esc(ocr.install_hint)}`}
      </div>

      </details>

      <div class="notice info" style="margin:12px 0 0">
        <strong>Privacy.</strong> CV files, extracted data, the database and all model inference
        stay on this machine. The only outbound connection this application makes is to the
        model server at ${esc(settings.llm.base_url)}. Full CV text is never written to the log.
      </div>

      <div class="section-title">Stopping the application</div>
      <p class="muted" style="margin-top:0">
        Local ATS keeps running in the background, so closing its window &mdash; or this browser
        tab &mdash; does not stop it, and CVs carry on being read. Opening the program again
        brings this page back. A run interrupted by a shutdown or a restart picks up where it
        left off, minus the CV that was being read at that moment.
      </p>
      <div class="btn-row">
        <button class="btn danger" id="btn-shutdown">Stop Local ATS</button>
        <span class="small muted">Nothing is deleted. Everything read so far is kept.</span>
      </div>
      <div id="shutdown-result" style="margin-top:10px"></div>
    </div></div>`;
}

function wireSettingsForms() {
  const value = (id) => document.getElementById(id).value;
  const number = (id) => Number(document.getElementById(id).value);
  const checked = (id) => document.getElementById(id).checked;

  wireShutdown();

  document.querySelectorAll('.weight-input').forEach((input) => {
    input.addEventListener('input', () => {
      const total = [...document.querySelectorAll('.weight-input')]
        .reduce((sum, element) => sum + Number(element.value || 0), 0);
      const badge = document.getElementById('weight-total');
      badge.textContent = `Weights total ${total.toFixed(0)}`;
      badge.className = `pill ${Math.abs(total - 100) < 0.01 ? 'ok' : 'warn'}`;
    });
  });

  const testButton = document.getElementById('btn-test-llm');
  if (testButton) testButton.addEventListener('click', async () => {
    const host = document.getElementById('llm-test-result');
    host.innerHTML = loading('Contacting the model server…');
    try {
      const result = await API.get('/api/system/llm');
      host.innerHTML = `<div class="notice ${result.available && result.model_present ? 'ok' : 'warn'}">
        ${esc(result.detail)} ${result.latency_ms !== null ? `Responded in ${result.latency_ms} ms.` : ''}</div>`;
    } catch (err) {
      host.innerHTML = `<div class="notice bad">${esc(err.message)}</div>`;
    }
  });

  document.querySelectorAll('button[data-save]').forEach((button) => {
    button.addEventListener('click', async () => {
      const section = button.dataset.save;
      button.disabled = true;
      const original = button.textContent;
      button.innerHTML = '<span class="spinner"></span> Saving…';

      let patch = {};
      try {
        if (section === 'llm') {
          patch = { llm: {
            provider: value('s-provider'), base_url: value('s-base-url'), model: value('s-model'),
            temperature: number('s-temperature'), context_length: number('s-context'),
            max_output_tokens: number('s-max-output'), timeout_seconds: number('s-timeout'),
            max_retries: number('s-retries'), max_input_chars: number('s-max-chars'),
            use_json_schema: checked('s-json-schema'), strip_thinking_tags: checked('s-strip-think'),
          } };
        } else if (section === 'ats') {
          patch = { ats: {
            weights: {
              skills: number('w-skills'), experience: number('w-experience'),
              seniority: number('w-seniority'), education: number('w-education'),
              industry: number('w-industry'), certifications: number('w-certifications'),
            },
            thresholds: {
              strong_match: number('t-strong'), recommended: number('t-recommended'),
              consider: number('t-consider'),
            },
            preferred_skill_credit: number('s-pref-credit'),
          } };
        } else {
          patch = {
            storage: {
              database_path: value('s-db'), cv_directory: value('s-cvdir'),
              export_directory: value('s-exportdir'), retention_days: number('s-retention'),
            },
            processing: {
              concurrency: number('s-concurrency'), retry_count: number('s-retry-count'),
              max_file_mb: number('s-max-mb'),
              duplicate_similarity_threshold: number('s-dupe'),
              generate_summary: checked('s-gen-summary'),
            },
            ocr: { enabled: checked('s-ocr-enabled'), engine: value('s-ocr-engine') },
          };
        }

        await API.put('/api/system/settings', patch);
        toast('Settings saved.', 'ok');

        if (section === 'ats') {
          button.innerHTML = '<span class="spinner"></span> Recalculating…';
          const result = await API.post('/api/jobs/rescore-all');
          toast(`Recalculated scores for ${result.jobs_rescored} job description(s) without re-reading any CV.`, 'ok');
        }
        if (section === 'llm') await refreshLlmStatus();
      } catch (err) {
        notify(err);
      } finally {
        button.disabled = false;
        button.textContent = original;
      }
    });
  });
}
