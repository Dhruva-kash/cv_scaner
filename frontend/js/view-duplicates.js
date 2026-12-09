/* Candidates that look like the same person, and what to do about a pair. */

async function renderDuplicates() {
  const content = document.getElementById('content');
  const data = await API.get('/api/duplicates');

  content.innerHTML = `
    <div class="card">
      <div class="card-head"><h3>Duplicate detection</h3><div class="spacer"></div>
        <button class="btn primary" id="btn-scan-dupes">Scan for duplicates</button></div>
      <div class="card-body">
        <p class="muted" style="margin-top:0">
          Compares file contents, extracted text, email addresses, phone numbers and names.
          Nothing is deleted automatically: confirm or dismiss each pair yourself.
        </p>
        <div class="btn-row">
          <span class="pill">${data.summary.total || 0} pairs found</span>
          <span class="pill warn">${data.summary.pending || 0} awaiting review</span>
          ${data.summary.confirmed ? `<span class="pill bad">${data.summary.confirmed} confirmed</span>` : ''}
          ${data.summary.dismissed ? `<span class="pill">${data.summary.dismissed} dismissed</span>` : ''}
        </div>
      </div>
    </div>
    <div id="dupe-list"></div>`;

  document.getElementById('btn-scan-dupes').addEventListener('click', async (event) => {
    event.target.disabled = true;
    event.target.innerHTML = '<span class="spinner"></span> Scanning…';
    try {
      const result = await API.post('/api/duplicates/scan');
      toast(`Compared ${result.comparisons} pair(s), found ${result.pairs_found} above ${result.threshold}%.`, 'ok');
      renderDuplicates();
    } catch (err) { notify(err); event.target.disabled = false; event.target.textContent = 'Scan for duplicates'; }
  });

  paintDuplicates(data.pairs);
}

function paintDuplicates(pairs) {
  const host = document.getElementById('dupe-list');
  if (!pairs.length) {
    host.innerHTML = `<div class="card"><div class="card-body">${emptyState(
      'No duplicates found', 'Run a scan, or the pool genuinely has no repeated CVs.', '⧉')}</div></div>`;
    return;
  }

  const side = (candidate) => `<div style="flex:1;min-width:210px">
    <div class="cell-strong">${esc(fmt.text(candidate.name))}</div>
    <div class="cell-sub">${esc(candidate.candidate_code)}</div>
    <dl class="kv small" style="margin-top:7px">
      <dt>Email</dt><dd>${esc(fmt.text(candidate.email))}</dd>
      <dt>Phone</dt><dd>${esc(fmt.text(candidate.phone))}</dd>
      <dt>Role</dt><dd>${esc(fmt.text(candidate.current_job_title))}</dd>
      <dt>File</dt><dd class="mono" style="font-size:11px">${esc(fmt.text(candidate.cv_filename))}</dd>
    </dl>
    <button class="btn sm" data-open="${candidate.id}" style="margin-top:7px">Open profile</button>
  </div>`;

  host.innerHTML = pairs.map((pair) => `
    <div class="card">
      <div class="card-head">
        <span class="badge-score ${pair.similarity >= 95 ? 'low' : 'moderate'}">${fmt.number(pair.similarity)}%</span>
        <h3>Possible duplicate</h3>
        <span class="pill">${esc(pair.match_type.replace('_', ' '))}</span>
        <div class="spacer"></div>
        <span class="pill ${pair.status === 'pending' ? 'warn' : ''}">${esc(pair.status)}</span>
      </div>
      <div class="card-body">
        <div style="display:flex;gap:24px;flex-wrap:wrap">${side(pair.candidate_a)}${side(pair.candidate_b)}</div>
        <div class="notice info" style="margin:14px 0 10px">
          ${pair.reasons.map((r) => `<div>${esc(r)}</div>`).join('')}</div>
        ${pair.status === 'pending' ? `<div class="btn-row">
          <button class="btn danger" data-review="confirmed" data-pair="${pair.id}">Confirm duplicate</button>
          <button class="btn" data-review="dismissed" data-pair="${pair.id}">Not a duplicate</button>
        </div>` : `<p class="small muted mb0">Reviewed ${fmt.dateTime(pair.reviewed_at)}.</p>`}
      </div>
    </div>`).join('');

  host.querySelectorAll('button[data-review]').forEach((button) => {
    button.addEventListener('click', async () => {
      try {
        await API.post(`/api/duplicates/${button.dataset.pair}/review`, { decision: button.dataset.review });
        toast('Recorded.', 'ok');
        renderDuplicates();
      } catch (err) { notify(err); }
    });
  });
  host.querySelectorAll('button[data-open]').forEach((button) => {
    button.addEventListener('click', () => openCandidate(Number(button.dataset.open)));
  });
}
