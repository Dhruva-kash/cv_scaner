/* Job descriptions: the list, the editor, uploading one as a file, and the
   detail panel. A saved job is what the candidate scores are computed against. */

async function renderJobs() {
  const content = document.getElementById('content');
  const data = await API.get('/api/jobs');
  state.jobs = data.jobs;

  content.innerHTML = `
    <div class="card">
      <div class="card-head"><h3>Add a job description</h3></div>
      <div class="card-body">
        <label class="field"><span>Role name</span>
          <input type="text" id="jd-name" placeholder="Senior Data Engineer - London"></label>
        <label class="field"><span>Job description text
          <span class="help">paste the full description</span></span>
          <textarea id="jd-text" rows="11" placeholder="Paste the job description here…"></textarea></label>
        <div class="btn-row">
          <button class="btn primary" id="btn-save-jd">Extract requirements and save</button>
          <span class="muted small">or</span>
          <input type="file" id="jd-file" accept=".txt,.md,.pdf,.docx,.rtf" style="font-size:13px">
          <button class="btn" id="btn-upload-jd">Upload a file</button>
        </div>
        <p class="small faint" style="margin-bottom:0">
          The local model reads the description once and stores its requirements. Scoring after
          that is pure arithmetic and never calls the model again.</p>
        <div id="jd-result" style="margin-top:14px"></div>
      </div>
    </div>

    <div class="card">
      <div class="card-head"><h3>Saved job descriptions</h3>
        <div class="spacer"></div>
        <span class="small muted">${data.jobs.length} saved</span></div>
      <div class="card-body tight" id="jd-list"></div>
    </div>`;

  document.getElementById('btn-save-jd').addEventListener('click', saveJobDescription);
  document.getElementById('btn-upload-jd').addEventListener('click', uploadJobDescription);
  paintJobList(data.jobs);
}

function paintJobList(jobs) {
  const host = document.getElementById('jd-list');
  if (!jobs.length) {
    host.innerHTML = `<div class="card-body">${emptyState(
      'No job descriptions yet',
      'Paste one above. Candidates cannot be scored until a job description exists.', '\u{1F4CB}')}</div>`;
    return;
  }

  host.innerHTML = `<div class="table-wrap"><table>
    <thead><tr><th>Role</th><th>Seniority</th><th class="num">Min Exp</th>
      <th>Required Skills</th><th class="num">Scored</th><th></th></tr></thead>
    <tbody>${jobs.map((job) => `<tr>
      <td><div class="cell-strong">${esc(job.name)}
        ${job.is_active ? '<span class="pill ok" style="margin-left:6px">active</span>' : ''}</div>
        <div class="cell-sub">${esc(fmt.text(job.job_title, ''))}</div></td>
      <td>${esc(fmt.text(job.seniority))}</td>
      <td class="num">${job.minimum_experience_years ? `${job.minimum_experience_years}+ yrs` : '—'}</td>
      <td><div class="truncate" style="max-width:300px">
        ${job.required_skills.slice(0, 6).map((s) => `<span class="tag">${esc(s)}</span>`).join('')}
        ${job.required_skills.length > 6 ? `<span class="cell-sub">+${job.required_skills.length - 6}</span>` : ''}
      </div></td>
      <td class="num">${fmt.int(job.scored_candidates)}</td>
      <td class="nowrap">
        <button class="btn sm" data-act="view" data-id="${job.id}">View</button>
        <button class="btn sm primary" data-act="score" data-id="${job.id}">Score</button>
        <button class="btn sm ghost" data-act="delete" data-id="${job.id}">Delete</button>
      </td></tr>`).join('')}</tbody></table></div>`;

  host.querySelectorAll('button[data-act]').forEach((button) => {
    button.addEventListener('click', () => handleJobAction(button.dataset.act, Number(button.dataset.id), button));
  });
}

async function handleJobAction(action, jobId, button) {
  if (action === 'view') return showJobDetail(jobId);

  if (action === 'score') {
    button.disabled = true;
    button.innerHTML = '<span class="spinner"></span>';
    try {
      const result = await API.post(`/api/jobs/${jobId}/score`);
      toast(`Scored ${result.candidates_scored} candidate(s) in ${result.duration_ms} ms.`, 'ok');
      state.jobId = jobId;
      await refreshJobs();
      await renderJobs();
    } catch (err) { notify(err); button.disabled = false; button.textContent = 'Score'; }
    return;
  }

  if (action === 'delete') {
    if (!window.confirm('Delete this job description and its scores? Candidate records are not affected.')) return;
    try {
      const result = await API.del(`/api/jobs/${jobId}`);
      toast(result.message, 'ok');
      if (state.jobId === jobId) state.jobId = null;
      await refreshJobs();
      await renderJobs();
    } catch (err) { notify(err); }
  }
}

async function saveJobDescription() {
  const name = document.getElementById('jd-name').value.trim();
  const text = document.getElementById('jd-text').value.trim();
  const host = document.getElementById('jd-result');
  const button = document.getElementById('btn-save-jd');

  if (!name) { toast('Give the role a name.', 'warn'); return; }
  if (text.length < 40) { toast('Paste the job description text first.', 'warn'); return; }

  button.disabled = true;
  host.innerHTML = loading('Reading the job description with the local model…');
  try {
    const job = await API.post('/api/jobs', { name, text, activate: true });
    state.jobId = job.id;
    await refreshJobs();
    host.innerHTML = `<div class="notice ok"><strong>Saved '${esc(job.name)}'.</strong>
      Extracted ${job.required_skills.length} required and ${job.preferred_skills.length} preferred skills.
      <button class="btn sm primary" id="btn-score-now" style="margin-left:8px">Score all candidates</button></div>
      ${jobRequirementSummary(job)}`;

    document.getElementById('btn-score-now').addEventListener('click', async (event) => {
      event.target.disabled = true;
      try {
        const result = await API.post(`/api/jobs/${job.id}/score`);
        toast(`Scored ${result.candidates_scored} candidate(s).`, 'ok');
        window.location.hash = 'dashboard';
      } catch (err) { notify(err); }
    });
    paintJobList((await API.get('/api/jobs')).jobs);
  } catch (err) {
    host.innerHTML = `<div class="notice bad">${esc(err.message)}</div>`;
  } finally {
    button.disabled = false;
  }
}

async function uploadJobDescription() {
  const input = document.getElementById('jd-file');
  const name = document.getElementById('jd-name').value.trim();
  const host = document.getElementById('jd-result');
  if (!input.files.length) { toast('Choose a file first.', 'warn'); return; }

  const form = new FormData();
  form.append('file', input.files[0]);
  host.innerHTML = loading('Reading the file…');
  try {
    const url = `/api/jobs/upload${name ? `?name=${encodeURIComponent(name)}` : ''}`;
    const job = await API.request(url, { method: 'POST', body: form });
    state.jobId = job.id;
    await refreshJobs();
    host.innerHTML = `<div class="notice ok"><strong>Saved '${esc(job.name)}'.</strong></div>
      ${jobRequirementSummary(job)}`;
    paintJobList((await API.get('/api/jobs')).jobs);
  } catch (err) {
    host.innerHTML = `<div class="notice bad">${esc(err.message)}</div>`;
  }
}

function jobRequirementSummary(job) {
  const list = (label, items, className) => items && items.length
    ? `<div style="margin-bottom:9px"><div class="section-title" style="margin:0 0 5px">${esc(label)}</div>
       ${items.map((item) => `<span class="tag ${className}">${esc(item)}</span>`).join('')}</div>` : '';

  return `<div class="grid two" style="margin-top:12px">
    <div>
      ${list('Required skills', job.required_skills, 'matched')}
      ${list('Preferred skills', job.preferred_skills, 'extra')}
      ${list('Certifications', job.certifications, '')}
    </div>
    <div>
      <dl class="kv">
        <dt>Job title</dt><dd>${esc(fmt.text(job.job_title))}</dd>
        <dt>Seniority</dt><dd>${esc(fmt.text(job.seniority))}</dd>
        <dt>Minimum experience</dt><dd>${job.minimum_experience_years || 0} years</dd>
        <dt>Education</dt><dd>${esc((job.education_requirements || []).join('; ') || 'Not specified')}</dd>
        <dt>Industry</dt><dd>${esc((job.industry_requirements || []).join(', ') || 'Not specified')}</dd>
        <dt>Read by</dt><dd class="mono small">${esc(fmt.text(job.extraction_model))}</dd>
      </dl>
    </div></div>`;
}

async function showJobDetail(jobId) {
  const job = await API.get(`/api/jobs/${jobId}`);
  openDrawer(job.name, job.job_title || '', `
    ${jobRequirementSummary(job)}
    <div class="section-title">Responsibilities</div>
    ${(job.responsibilities || []).length
      ? `<ul>${job.responsibilities.map((r) => `<li>${esc(r)}</li>`).join('')}</ul>`
      : '<p class="muted">None extracted.</p>'}
    <div class="section-title">Original text</div>
    <pre class="mono small" style="white-space:pre-wrap;background:var(--surface-2);padding:12px;border-radius:6px;max-height:340px;overflow:auto">${esc(job.raw_text || '')}</pre>`);
}
