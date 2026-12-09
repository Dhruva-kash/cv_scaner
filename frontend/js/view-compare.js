/* Side-by-side comparison of the ticked candidates, requirement by
   requirement. updateSelectionInfo() lives in view-candidates.js. */

async function renderCompare() {
  const content = document.getElementById('content');
  const ids = [...state.selection];

  if (ids.length < 2) {
    content.innerHTML = `<div class="card"><div class="card-body">${emptyState(
      'Select at least 2 candidates',
      `Go to the Candidates page, tick the candidates you want to compare, then come back. You currently have ${ids.length} selected. There is no upper limit; the table scrolls sideways.`,
      '⇄')}
      <div class="btn-row" style="justify-content:center">
        <a class="btn primary" href="#candidates">Go to Candidates</a></div></div></div>`;
    return;
  }

  content.innerHTML = loading('Building the comparison…');
  try {
    const data = await API.post('/api/candidates/compare', { candidate_ids: ids, job_id: state.jobId });
    paintComparison(data);
  } catch (err) {
    content.innerHTML = `<div class="notice bad">${esc(err.message)}</div>`;
  }
}

function paintComparison(data) {
  const content = document.getElementById('content');
  const codes = data.candidates.map((c) => c.candidate_code);

  const headers = data.candidates.map((c) => `<th>
    <div class="cell-strong">${esc(c.name)}</div>
    <div class="cell-sub">${esc(c.candidate_code)}</div>
    ${data.strongest && data.strongest.candidate_code === c.candidate_code
      ? '<span class="pill ok" style="margin-top:4px">strongest on these criteria</span>' : ''}
  </th>`).join('');

  const metricRows = data.metrics.map((metric) => `<tr>
    <td class="cell-strong">${esc(metric.metric)}</td>
    ${codes.map((code) => {
      const isBest = metric.best === code && metric.higher_is_better;
      return `<td class="${isBest ? 'best' : ''}">${esc(metric.values[code])}</td>`;
    }).join('')}
  </tr>`).join('');

  const matrixRows = (data.requirement_matrix || []).map((row) => `<tr>
    <td><span class="pill ${row.kind === 'Required' ? 'info' : ''}">${esc(row.kind)}</span>
      <span style="margin-left:6px">${esc(row.requirement)}</span></td>
    ${codes.map((code) => {
      const hit = row.candidates[code];
      return `<td>${hit
        ? `<span class="tag matched">${esc(hit)}</span>`
        : '<span class="faint">not evidenced</span>'}</td>`;
    }).join('')}
  </tr>`).join('');

  content.innerHTML = `
    <div class="card">
      <div class="card-head"><h3>Comparison</h3>
        <span class="pill info">${data.candidates.length} candidates</span>
        <div class="spacer"></div>
        ${data.job ? `<span class="small muted">against ${esc(data.job.name)}</span>` : ''}
        <button class="btn sm primary" id="btn-export-compare">Export to Excel</button>
        <button class="btn sm ghost" id="btn-clear-compare">Clear selection</button></div>
      <div class="card-body tight">
        <div class="table-wrap"><table class="compare-table">
          <thead><tr><th style="min-width:170px">Metric</th>${headers}</tr></thead>
          <tbody>${metricRows}</tbody></table></div>
      </div>
    </div>

    ${matrixRows ? `<div class="card">
      <div class="card-head"><h3>Requirement by requirement</h3></div>
      <div class="card-body tight"><div class="table-wrap"><table class="compare-table">
        <thead><tr><th style="min-width:220px">Requirement</th>
          ${data.candidates.map((c) => `<th>${esc(c.name)}</th>`).join('')}</tr></thead>
        <tbody>${matrixRows}</tbody></table></div></div></div>` : ''}

    <div class="grid two">
      <div class="card"><div class="card-head"><h3>Skills in common</h3></div>
        <div class="card-body">${data.common_skills.length
          ? data.common_skills.map((s) => `<span class="tag matched">${esc(s)}</span>`).join('')
          : '<p class="muted mb0">No skills are shared by all of these candidates.</p>'}</div></div>

      <div class="card"><div class="card-head"><h3>Unique to each candidate</h3></div>
        <div class="card-body">${data.candidates.map((c) => `
          <div style="margin-bottom:12px">
            <div class="cell-strong small">${esc(c.name)}</div>
            ${(data.unique_skills[c.candidate_code] || []).length
              ? data.unique_skills[c.candidate_code].slice(0, 14)
                  .map((s) => `<span class="tag extra">${esc(s)}</span>`).join('')
              : '<span class="faint small">Nothing unique to this candidate.</span>'}
          </div>`).join('')}</div></div>
    </div>

    <div class="card"><div class="card-head"><h3>Strengths and gaps</h3></div>
      <div class="card-body"><div class="grid three">
        ${data.candidates.map((c) => `<div>
          <div class="cell-strong" style="margin-bottom:7px">${esc(c.name)}</div>
          <div class="section-title" style="margin-top:0">Strengths</div>
          ${c.strengths.length ? `<ul class="small" style="padding-left:17px;margin:0 0 10px">
            ${c.strengths.map((s) => `<li>${esc(s)}</li>`).join('')}</ul>`
            : '<p class="faint small">None recorded.</p>'}
          <div class="section-title">Not evidenced for this role</div>
          ${c.missing_requirements.length ? `<div>${c.missing_requirements.slice(0, 8)
            .map((m) => `<span class="tag missing">${esc(m)}</span>`).join('')}</div>`
            : '<p class="faint small">Nothing missing.</p>'}
        </div>`).join('')}
      </div></div></div>

    <p class="small faint">${esc(data.note)}</p>`;

  document.getElementById('btn-clear-compare').addEventListener('click', () => {
    state.selection.clear();
    updateSelectionInfo();
    renderCompare();
  });

  document.getElementById('btn-export-compare').addEventListener('click', async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    button.textContent = 'Building…';
    try {
      const result = await API.post('/api/exports/compare', {
        candidate_ids: [...state.selection], job_id: state.jobId,
      });
      window.location.href = result.download_url;
      toast(`Export ready: ${result.file}`, 'ok');
    } catch (err) { notify(err); }
    finally {
      button.disabled = false;
      button.textContent = 'Export to Excel';
    }
  });
}
