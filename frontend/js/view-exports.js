/* The Excel exports: what has been written, and writing a new one.
   doExport() is also called by the candidate table's toolbar. */

async function renderExports() {
  const content = document.getElementById('content');
  const data = await API.get('/api/exports');

  content.innerHTML = `
    <div class="card">
      <div class="card-head"><h3>Create an export</h3></div>
      <div class="card-body">
        <p class="muted" style="margin-top:0">
          Produces a formatted workbook with nine sheets: a dashboard with charts, the full
          candidate database, skills, employment, education, ATS analysis, certifications,
          data quality flags and the processing log.
        </p>
        <div class="btn-row">
          <button class="btn primary" data-scope="all">Export all candidates</button>
          <button class="btn" data-scope="filtered">Export current filters</button>
          <button class="btn" data-scope="shortlist">Export shortlist</button>
          ${state.selection.size ? `<button class="btn" data-scope="selection">
            Export ${state.selection.size} selected</button>` : ''}
        </div>
        <div id="export-result" style="margin-top:14px"></div>
      </div>
    </div>

    <div class="card">
      <div class="card-head"><h3>Previous exports</h3><div class="spacer"></div>
        <span class="small muted mono">${esc(data.directory)}</span></div>
      <div class="card-body tight">${data.exports.length ? `
        <div class="table-wrap"><table>
          <thead><tr><th>File</th><th class="num">Size</th><th>Created</th><th></th></tr></thead>
          <tbody>${data.exports.map((file) => `<tr>
            <td class="mono">${esc(file.file)}</td>
            <td class="num">${file.size_kb} KB</td>
            <td class="small muted">${fmt.dateTime(new Date(file.modified * 1000).toISOString())}</td>
            <td class="nowrap">
              <a class="btn sm" href="${esc(file.download_url)}" download>Download</a>
              <button class="btn sm ghost" data-del="${esc(file.file)}">Delete</button>
            </td></tr>`).join('')}</tbody></table></div>`
        : `<div class="card-body">${emptyState('No exports yet', 'Create one above.', '⤓')}</div>`}
      </div>
    </div>`;

  content.querySelectorAll('button[data-scope]').forEach((button) => {
    button.addEventListener('click', () => doExport(button.dataset.scope, button));
  });
  content.querySelectorAll('button[data-del]').forEach((button) => {
    button.addEventListener('click', async () => {
      if (!window.confirm(`Delete ${button.dataset.del}?`)) return;
      try { await API.del(`/api/exports/${encodeURIComponent(button.dataset.del)}`); renderExports(); }
      catch (err) { notify(err); }
    });
  });
}

async function doExport(scope, button, filename) {
  const host = document.getElementById('export-result');
  if (button) { button.disabled = true; button.innerHTML = '<span class="spinner"></span> Building…'; }
  if (host) host.innerHTML = loading('Building the workbook…');

  try {
    const result = await API.post('/api/exports', {
      scope,
      filters: activeFilters(),
      candidate_ids: [...state.selection],
      job_id: state.jobId,
      filename: filename || null,
    });

    const message = `<div class="notice ok">
      <strong>${esc(result.file)}</strong> created with ${result.candidates} candidate(s)
      across ${result.sheets.length} sheets.
      <a class="btn sm primary" href="${esc(result.download_url)}" download
        style="margin-left:8px">Download</a></div>`;

    if (host) host.innerHTML = message; else toast(`Export ready: ${result.file}`, 'ok');
    // Hand the file straight to the browser so the recruiter does not hunt for it.
    window.location.href = result.download_url;
  } catch (err) {
    if (host) host.innerHTML = `<div class="notice bad">${esc(err.message)}</div>`;
    else notify(err);
  } finally {
    if (button) { button.disabled = false; button.textContent = `Export ${scope}`; }
  }
}
