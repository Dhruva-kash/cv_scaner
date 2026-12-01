/* Candidate table, job descriptions, comparison, analytics, duplicates,
   exports, settings, and the candidate detail drawer. */

/* =============================================================== CANDIDATES */

async function renderCandidates() {
  const content = document.getElementById('content');
  content.innerHTML = `
    <div class="card">
      <div class="card-head">
        <div class="search-box">
          <input type="search" id="nl-search"
            placeholder="Search by keyword, name, skill, or describe who you want">
        </div>
        <button class="btn" id="btn-nl">Search</button>
        <button class="btn ghost" id="btn-toggle-filters">Filters</button>
        <div class="spacer"></div>
        <span id="selection-info" class="small muted"></span>
        <button class="btn sm" id="btn-compare-sel"
          title="Tick two or more candidates, then compare them side by side">Compare</button>
        <button class="btn sm" id="btn-shortlist-sel"
          title="Tick the candidates to shortlist">Shortlist</button>
        <button class="btn sm danger" id="btn-remove-sel"
          title="Tick the candidates to remove, or open one and use Remove CV there">Remove CV</button>
        <button class="btn sm primary" id="btn-export-filtered">Export Excel</button>
      </div>
      <div class="card-body" id="filter-panel" hidden></div>
      <div id="search-meta"></div>
      <div class="card-body tight" id="candidate-table">${loading()}</div>
    </div>`;

  document.getElementById('btn-toggle-filters').addEventListener('click', toggleFilters);
  document.getElementById('btn-nl').addEventListener('click', runNaturalSearch);
  document.getElementById('nl-search').addEventListener('keydown', (event) => {
    if (event.key === 'Enter') runNaturalSearch();
  });
  document.getElementById('btn-compare-sel').addEventListener('click', () => {
    if (state.selection.size < 2) { needSelection('compare', 2); return; }
    window.location.hash = 'compare';
  });
  document.getElementById('btn-shortlist-sel').addEventListener('click', shortlistSelection);
  document.getElementById('btn-remove-sel').addEventListener('click', removeSelection);
  document.getElementById('btn-export-filtered').addEventListener('click', exportCurrentView);

  await loadCandidates();
}

async function toggleFilters() {
  const panel = document.getElementById('filter-panel');
  panel.hidden = !panel.hidden;
  if (panel.hidden) return;

  if (!state.filterOptions) {
    panel.innerHTML = loading('Loading filter values…');
    state.filterOptions = await API.get('/api/candidates/filters/options');
  }
  renderFilterPanel();
}

function renderFilterPanel() {
  const panel = document.getElementById('filter-panel');
  const options = state.filterOptions || {};
  const f = state.filters;

  const optionList = (items, limit = 60) => (items || []).slice(0, limit)
    .map((item) => `<option value="${esc(item.value)}">${esc(item.value)} (${item.count})</option>`).join('');

  panel.innerHTML = `
    <div class="filter-panel">
      <label class="field"><span>Minimum ATS score</span>
        <input type="number" id="f-min-score" min="0" max="100" step="1"
          value="${f.minimum_score ?? ''}" placeholder="e.g. 80"></label>

      <label class="field"><span>Minimum experience <span class="help">(years)</span></span>
        <input type="number" id="f-min-exp" min="0" step="0.5"
          value="${f.minimum_experience ?? ''}" placeholder="e.g. 5"></label>

      <label class="field"><span>Maximum experience <span class="help">(years)</span></span>
        <input type="number" id="f-max-exp" min="0" step="0.5"
          value="${f.maximum_experience ?? ''}" placeholder="any"></label>

      <label class="field"><span>Education level</span>
        <select id="f-education"><option value="">Any</option>
          ${['Doctorate', 'Masters', 'MBA', 'Bachelors', 'Diploma', 'High School']
            .map((level) => `<option value="${level}"
              ${f.education_levels.includes(level) ? 'selected' : ''}>${level} or higher</option>`).join('')}
        </select></label>

      <label class="field"><span>Recommendation</span>
        <select id="f-recommendation"><option value="">Any</option>
          ${['Strong Match', 'Recommended', 'Consider', 'Low Match']
            .map((r) => `<option value="${r}" ${f.recommendations.includes(r) ? 'selected' : ''}>${r}</option>`).join('')}
        </select></label>

      <label class="field"><span>Status</span>
        <select id="f-status"><option value="">Any</option>
          ${state.statuses.map((s) => `<option value="${esc(s)}"
            ${f.statuses.includes(s) ? 'selected' : ''}>${esc(s)}</option>`).join('')}
        </select></label>

      <label class="field"><span>Location</span>
        <input list="dl-locations" id="f-location" value="${esc(f.locations[0] || '')}" placeholder="any">
        <datalist id="dl-locations">${optionList(options.locations)}</datalist></label>

      <label class="field"><span>Current company</span>
        <input list="dl-companies" id="f-company" value="${esc(f.companies[0] || '')}" placeholder="any">
        <datalist id="dl-companies">${optionList(options.companies)}</datalist></label>

      <label class="field"><span>Job title</span>
        <input list="dl-titles" id="f-title" value="${esc(f.job_titles[0] || '')}" placeholder="any">
        <datalist id="dl-titles">${optionList(options.job_titles)}</datalist></label>

      <label class="field"><span>Institution</span>
        <input list="dl-institutions" id="f-institution" value="${esc(f.institutions[0] || '')}" placeholder="any">
        <datalist id="dl-institutions">${optionList(options.institutions)}</datalist></label>

      <label class="field"><span>Industry</span>
        <input list="dl-industries" id="f-industry" value="${esc(f.industries[0] || '')}" placeholder="any">
        <datalist id="dl-industries">${optionList(options.industries)}</datalist></label>

      <label class="field"><span>Certification</span>
        <input list="dl-certs" id="f-certification" value="${esc(f.certifications[0] || '')}" placeholder="any">
        <datalist id="dl-certs">${optionList(options.certifications)}</datalist></label>
    </div>

    <div class="field"><span style="display:block;font-size:12px;font-weight:600;color:var(--text-muted);margin-bottom:4px">
      Skills</span>
      <div class="chip-input" id="skill-chips">
        ${f.skills.map((skill) => `<span class="chip">${esc(skill)}
          <button data-skill="${esc(skill)}" title="Remove">&times;</button></span>`).join('')}
        <input type="text" id="skill-add" list="dl-skills" placeholder="Type a skill and press Enter">
      </div>
      <datalist id="dl-skills">${optionList(state.filterOptions.skills, 200)}</datalist>
      <label class="inline-check" style="margin-top:8px">
        <input type="checkbox" id="f-skills-all" ${f.skills_match_all ? 'checked' : ''}>
        Candidate must have every listed skill
      </label>
    </div>

    <div class="btn-row">
      <label class="inline-check"><input type="checkbox" id="f-shortlisted"
        ${f.shortlisted_only ? 'checked' : ''}> Shortlisted only</label>
      <div class="spacer" style="flex:1"></div>
      <button class="btn ghost" id="btn-clear-filters">Clear all</button>
      <button class="btn primary" id="btn-apply-filters">Apply filters</button>
    </div>`;

  panel.querySelectorAll('.chip button').forEach((button) => {
    button.addEventListener('click', () => {
      state.filters.skills = state.filters.skills.filter((s) => s !== button.dataset.skill);
      renderFilterPanel();
    });
  });

  const skillInput = document.getElementById('skill-add');
  skillInput.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    const value = skillInput.value.trim();
    if (value && !state.filters.skills.includes(value)) {
      state.filters.skills.push(value);
      renderFilterPanel();
      document.getElementById('skill-add').focus();
    }
  });

  document.getElementById('btn-apply-filters').addEventListener('click', applyFilters);
  document.getElementById('btn-clear-filters').addEventListener('click', () => {
    state.filters = emptyFilters();
    state.page = 1;
    renderFilterPanel();
    loadCandidates();
  });
}

function applyFilters() {
  const num = (id) => {
    const value = document.getElementById(id).value.trim();
    return value === '' ? null : Number(value);
  };
  const one = (id) => {
    const value = document.getElementById(id).value.trim();
    return value ? [value] : [];
  };

  state.filters.minimum_score = num('f-min-score');
  state.filters.minimum_experience = num('f-min-exp');
  state.filters.maximum_experience = num('f-max-exp');
  state.filters.education_levels = one('f-education');
  state.filters.recommendations = one('f-recommendation');
  state.filters.statuses = one('f-status');
  state.filters.locations = one('f-location');
  state.filters.companies = one('f-company');
  state.filters.job_titles = one('f-title');
  state.filters.institutions = one('f-institution');
  state.filters.industries = one('f-industry');
  state.filters.certifications = one('f-certification');
  state.filters.skills_match_all = document.getElementById('f-skills-all').checked;
  state.filters.shortlisted_only = document.getElementById('f-shortlisted').checked;
  state.page = 1;
  loadCandidates();
}

async function runNaturalSearch() {
  const query = document.getElementById('nl-search').value.trim();
  const meta = document.getElementById('search-meta');
  const table = document.getElementById('candidate-table');

  if (!query) { state.filters = emptyFilters(); meta.innerHTML = ''; return loadCandidates(); }

  const isKeyword = query.split(/\s+/).length <= 3 && !/\b(?:with|who|and|more|than|years?|experience)\b/i.test(query);
  if (isKeyword) {
    // keyword_query, not keywords: the backend searches for each word of it
    // separately, so "python london" finds a Londoner who knows Python rather
    // than needing that exact pair of words in one field.
    state.filters = Object.assign(emptyFilters(), { keyword_query: query });
    state.page = 1;
    meta.innerHTML = `<div class="card-body" style="padding-top:0"><div class="notice info">
      Keyword search: <span class="pill info">${esc(query)}</span>
      <button class="btn sm ghost" id="btn-clear-nl" style="margin-left:8px">Clear</button></div></div>`;
    document.getElementById('btn-clear-nl').addEventListener('click', () => {
      document.getElementById('nl-search').value = ''; state.filters = emptyFilters(); meta.innerHTML = ''; loadCandidates();
    });
    return loadCandidates();
  }

  table.innerHTML = loading('Translating your request into filters…');
  try {
    const result = await API.post('/api/candidates/search/natural', {
      query, job_id: state.jobId, page: 1, page_size: state.pageSize,
      sort_by: state.sortBy, sort_desc: state.sortDesc,
    });

    state.lastSearch = result;
    state.page = 1;
    Object.assign(state.filters, emptyFilters(), result.interpreted_filters);

    const readable = Object.entries(result.interpreted_filters)
      .filter(([, value]) => value !== null && value !== false &&
        !(Array.isArray(value) && !value.length))
      .map(([key, value]) => `<span class="pill info">${esc(key.replace(/_/g, ' '))}: ${esc(
        Array.isArray(value) ? value.join(', ') : value)}</span>`)
      .join(' ');

    meta.innerHTML = `<div class="card-body" style="padding-top:0">
      <div class="notice ${result.translation.translated ? 'info' : 'warn'}">
        ${result.translation.translated
          ? `Read as: ${readable || '<span class="muted">no filters</span>'}`
          : `The model could not translate that, so it ran as a keyword search for
             ${(result.translation.terms || []).map((t) => `<span class="pill info">${esc(t)}</span>`).join(' ')
             || '<span class="muted">your phrase</span>'}. ${esc(result.translation.reason || '')}`}
        <button class="btn sm ghost" id="btn-clear-nl" style="margin-left:8px">Clear</button>
      </div></div>`;

    document.getElementById('btn-clear-nl').addEventListener('click', () => {
      document.getElementById('nl-search').value = '';
      state.filters = emptyFilters();
      meta.innerHTML = '';
      loadCandidates();
    });

    paintCandidateTable(result);
  } catch (err) {
    table.innerHTML = `<div class="card-body"><div class="notice bad">${esc(err.message)}</div></div>`;
  }
}

async function loadCandidates() {
  const table = document.getElementById('candidate-table');
  if (!table) return;
  table.innerHTML = loading();
  try {
    const result = await API.post('/api/candidates/search', {
      filters: activeFilters(), job_id: state.jobId,
      sort_by: state.sortBy, sort_desc: state.sortDesc,
      page: state.page, page_size: state.pageSize,
    });
    state.lastSearch = result;
    paintCandidateTable(result);
  } catch (err) {
    table.innerHTML = `<div class="card-body"><div class="notice bad">${esc(err.message)}</div></div>`;
  }
}

const COLUMNS = [
  { key: 'rank', label: '#', sortable: false, className: 'num' },
  { key: 'name', label: 'Candidate', sortable: true },
  { key: 'contact', label: 'Contact', sortable: false },
  { key: 'current_job_title', label: 'Current Role', sortable: true },
  { key: 'position_applied', label: 'Applied For', sortable: false },
  { key: 'total_experience_years', label: 'Experience', sortable: true, className: 'num' },
  { key: 'highest_qualification', label: 'Education', sortable: true },
  { key: 'top_skills', label: 'Top Skills', sortable: false },
  { key: 'score', label: 'ATS', sortable: true, className: 'num' },
  { key: 'recommendation', label: 'Recommendation', sortable: true },
  { key: 'status', label: 'Status', sortable: true },
];

/* Email and LinkedIn as real links.

   The row itself opens the candidate drawer, and a recruiter clicking the mail
   icon wants their mail client, not the profile. These links said so with an
   inline click handler, which the content security policy blocks; the row's
   own handler ignores them by class instead. */
function contactCell(candidate) {
  const email = candidate.email
    ? `<a class="icon-link" href="mailto:${encodeURIComponent(candidate.email)}"
         title="${esc(candidate.email)}">@</a>`
    : '<span class="icon-link disabled" title="No email found">@</span>';

  const linkedin = candidate.linkedin
    ? `<a class="icon-link" href="${safeUrl(candidate.linkedin)}" target="_blank"
         rel="noopener noreferrer" title="${esc(candidate.linkedin)}">in</a>`
    : '<span class="icon-link disabled" title="No LinkedIn found">in</span>';

  const phone = candidate.phone
    ? `<a class="icon-link" href="tel:${esc(String(candidate.phone).replace(/[^\d+]/g, ''))}"
         title="${esc(candidate.phone)}">&#9742;</a>`
    : '';

  return `<div class="contact-row">${email}${linkedin}${phone}</div>
    ${candidate.email
      ? `<a class="cell-sub contact-link" href="mailto:${encodeURIComponent(candidate.email)}"
           >${esc(candidate.email)}</a>`
      : '<span class="cell-sub faint">No email found</span>'}`;
}

/* The two strongest qualifications, highest first. */
function educationCell(candidate) {
  const rows = candidate.top_education || [];
  if (!rows.length) {
    return `<span class="faint small">${esc(fmt.text(candidate.highest_qualification, 'Not found'))}</span>`;
  }
  return `<div class="edu-stack">${rows.map((e, index) => `
    <div class="edu-line ${index ? 'second' : ''}" title="${esc(e.full_label)}">
      <span class="lvl">${esc(e.level)}</span>
      <span class="what">${esc(e.degree || e.label)}${e.specialization && !(e.degree || '').toLowerCase().includes(String(e.specialization).toLowerCase())
        ? ` &middot; ${esc(e.specialization)}` : ''}${e.institution
        ? `<span class="edu-inst">${esc(e.institution)}</span>` : ''}</span>
    </div>`).join('')}</div>`;
}

function paintCandidateTable(result) {
  const table = document.getElementById('candidate-table');

  if (!result.total) {
    table.innerHTML = `<div class="card-body">${emptyState(
      'No candidates match',
      hasActiveFilters()
        ? 'Try relaxing the filters, or clear them to see the whole pool.'
        : 'Process some CVs first, from the Upload CVs page.',
      '\u{1F50D}')}</div>`;
    updateSelectionInfo();
    return;
  }

  const header = COLUMNS.map((column) => {
    const active = state.sortBy === column.key ||
      (column.key === 'name' && state.sortBy === 'name');
    const arrow = active ? `<span class="arrow">${state.sortDesc ? '▼' : '▲'}</span>` : '';
    return `<th class="${column.className || ''} ${column.sortable ? 'sortable' : ''}"
      ${column.sortable ? `data-sort="${column.key}"` : ''}>${esc(column.label)}${arrow}</th>`;
  }).join('');

  const rows = result.candidates.map((candidate) => {
    const selected = state.selection.has(candidate.id);
    return `<tr class="clickable ${selected ? 'selected' : ''}" data-id="${candidate.id}">
      <td class="row-tools"><input type="checkbox" class="row-check" data-id="${candidate.id}"
        ${selected ? 'checked' : ''}>
        <button class="row-remove" data-remove="${candidate.id}" data-name="${esc(candidate.name || candidate.candidate_code)}"
          title="Remove this CV">&times;</button></td>
      <td class="num muted">${candidate.rank}</td>
      <td><div class="cell-strong">${esc(candidate.name)}</div>
          <div class="cell-sub">${esc(candidate.candidate_code)}${candidate.is_shortlisted
            ? ' &middot; <span style="color:var(--success)">shortlisted</span>' : ''}</div>
          <div class="cell-sub truncate">${esc(fmt.text(candidate.location, ''))}</div></td>
      <td>${contactCell(candidate)}</td>
      <td><div class="truncate">${esc(fmt.text(candidate.current_job_title))}</div>
          <div class="cell-sub truncate">${esc(fmt.text(candidate.current_company, ''))}</div></td>
      <td>${candidate.position_applied
        ? `<div class="truncate" style="max-width:170px">${esc(candidate.position_applied)}</div>
           <div class="cell-sub">from cover letter</div>`
        : candidate.company_applied_to
        ? `<div class="truncate" style="max-width:170px">${esc(candidate.company_applied_to)}</div>
           <div class="cell-sub">employer named, not the role</div>`
        : '<span class="faint small">Not stated</span>'}</td>
      <td class="num">${fmt.years(candidate.total_experience_years)}</td>
      <td>${educationCell(candidate)}</td>
      <td><div class="truncate" style="max-width:230px">${candidate.top_skills.slice(0, 4)
        .map((skill) => `<span class="tag">${esc(skill)}</span>`).join('')}
        ${candidate.skill_count > 4 ? `<span class="cell-sub">+${candidate.skill_count - 4}</span>` : ''}</div></td>
      <td class="num">${state.jobId ? scoreBadge(candidate.ats_score) : '<span class="faint small">—</span>'}</td>
      <td>${state.jobId ? recommendationPill(candidate.recommendation) : '<span class="faint small">—</span>'}</td>
      <td><span class="pill">${esc(candidate.status)}</span></td>
    </tr>`;
  }).join('');

  const start = (result.page - 1) * result.page_size + 1;
  const end = Math.min(result.total, result.page * result.page_size);

  table.innerHTML = `
    <div class="table-wrap"><table>
      <thead><tr><th style="width:58px"><input type="checkbox" id="check-all"></th>${header}</tr></thead>
      <tbody>${rows}</tbody></table></div>
    <div class="btn-row" style="padding:11px 16px;border-top:1px solid var(--border)">
      <span class="small muted">Showing ${start}–${end} of ${fmt.int(result.total)}</span>
      <div class="spacer" style="flex:1"></div>
      <button class="btn sm" id="page-prev" ${result.page <= 1 ? 'disabled' : ''}>Previous</button>
      <span class="small muted">Page ${result.page} of ${result.pages}</span>
      <button class="btn sm" id="page-next" ${result.page >= result.pages ? 'disabled' : ''}>Next</button>
      <select id="page-size" style="width:auto">
        ${[25, 50, 100, 200].map((size) => `<option value="${size}"
          ${size === result.page_size ? 'selected' : ''}>${size} per page</option>`).join('')}
      </select>
    </div>`;

  table.querySelectorAll('th[data-sort]').forEach((th) => {
    th.addEventListener('click', () => {
      const key = th.dataset.sort;
      if (state.sortBy === key) state.sortDesc = !state.sortDesc;
      else { state.sortBy = key; state.sortDesc = key === 'score' || key === 'total_experience_years'; }
      loadCandidates();
    });
  });

  table.querySelectorAll('tbody tr').forEach((row) => {
    row.addEventListener('click', (event) => {
      // Clicking the row opens the profile, but the controls inside it do
      // their own job: ticking a candidate, removing a CV or writing an email
      // must not also open the drawer. Each of those used to stop the click
      // itself through an inline handler, which the content security policy
      // now blocks, so the row declines the click instead.
      if (event.target.closest('.row-tools, .icon-link, .contact-link')) return;
      openCandidate(Number(row.dataset.id));
    });
  });

  table.querySelectorAll('.row-remove').forEach((button) => {
    button.addEventListener('click', async () => {
      if (!await confirmRemoval([button.dataset.name])) return;
      button.disabled = true;
      try {
        const result = await API.del(`/api/candidates/${button.dataset.remove}`);
        state.selection.delete(Number(button.dataset.remove));
        toast(result.message, 'ok', 9000);
      } catch (err) { notify(err); button.disabled = false; }
      loadCandidates();
    });
  });

  table.querySelectorAll('.row-check').forEach((check) => {
    check.addEventListener('change', () => {
      const id = Number(check.dataset.id);
      if (check.checked) state.selection.add(id); else state.selection.delete(id);
      check.closest('tr').classList.toggle('selected', check.checked);
      updateSelectionInfo();
    });
  });

  const checkAll = document.getElementById('check-all');
  const allChecked = result.candidates.length > 0 &&
    result.candidates.every((c) => state.selection.has(c.id));
  checkAll.checked = allChecked;

  checkAll.addEventListener('change', (event) => {
    result.candidates.forEach((candidate) => {
      if (event.target.checked) state.selection.add(candidate.id);
      else state.selection.delete(candidate.id);
    });
    paintCandidateTable(result);
  });

  document.getElementById('page-prev').addEventListener('click', () => {
    state.page = Math.max(1, state.page - 1); loadCandidates();
  });
  document.getElementById('page-next').addEventListener('click', () => {
    state.page += 1; loadCandidates();
  });
  document.getElementById('page-size').addEventListener('change', (event) => {
    state.pageSize = Number(event.target.value); state.page = 1; loadCandidates();
  });

  updateSelectionInfo();
}

function updateSelectionInfo() {
  const info = document.getElementById('selection-info');
  const compare = document.getElementById('btn-compare-sel');
  const shortlist = document.getElementById('btn-shortlist-sel');
  const remove = document.getElementById('btn-remove-sel');
  if (!info) return;

  const count = state.selection.size;
  info.textContent = count ? `${count} selected` : '';
  if (compare) compare.classList.toggle('needs-selection', count < 2);
  if (shortlist) shortlist.classList.toggle('needs-selection', count === 0);
  if (remove) {
    remove.classList.toggle('needs-selection', count === 0);
    remove.textContent = count > 1 ? `Remove ${count} CVs` : 'Remove CV';
  }

  const badge = document.getElementById('badge-compare');
  if (badge) {
    badge.hidden = count < 2;
    badge.textContent = count;
  }
}

/* Clicking one of these with nothing ticked used to do nothing at all. */
function needSelection(action, minimum = 1) {
  toast(minimum > 1
    ? `Tick at least ${minimum} candidates first, using the boxes on the left of the table, then ${action}.`
    : `Tick the candidates to ${action} first, using the boxes on the left of the table.`, 'warn', 6000);
}

async function shortlistSelection() {
  if (!state.selection.size) { needSelection('shortlist'); return; }
  try {
    const result = await API.post('/api/candidates/bulk-update', {
      candidate_ids: [...state.selection], is_shortlisted: true, status: 'Shortlisted',
    });
    toast(`${result.updated} candidate(s) shortlisted.`, 'ok');
    loadCandidates();
  } catch (err) { notify(err); }
}

async function removeSelection() {
  const ids = [...state.selection];
  if (!ids.length) { needSelection('remove'); return; }
  // Names for the confirmation, from the rows on this page where available.
  const shown = new Map(((state.lastSearch || {}).candidates || []).map((c) => [c.id, c.name || c.candidate_code]));
  const names = ids.map((id) => shown.get(id) || `candidate ${id}`);
  if (!await confirmRemoval(names)) return;

  const button = document.getElementById('btn-remove-sel');
  if (button) { button.disabled = true; button.innerHTML = '<span class="spinner"></span> Removing…'; }
  try {
    const result = await API.post('/api/candidates/bulk-remove', { candidate_ids: ids });
    ids.forEach((id) => state.selection.delete(id));
    toast(result.message, 'ok', 9000);
  } catch (err) { notify(err); }
  loadCandidates();
}

async function exportCurrentView() {
  const scope = state.selection.size ? 'selection' : (hasActiveFilters() ? 'filtered' : 'all');
  await doExport(scope);
}

/* ============================================================ JOB DESCRIPTIONS */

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

/* ================================================================== COMPARE */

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

/* ================================================================ ANALYTICS */

async function renderAnalytics() {
  const content = document.getElementById('content');
  const data = await API.post('/api/dashboard', { filters: activeFilters(), job_id: state.jobId });

  if (!data.kpis.total_candidates) {
    content.innerHTML = `<div class="card"><div class="card-body">${emptyState(
      'Nothing to analyse yet', 'Process some CVs first.', '↗')}</div></div>`;
    return;
  }

  const panel = (title, body) => `<div class="card">
    <div class="card-head"><h3>${esc(title)}</h3></div>
    <div class="card-body">${body}</div></div>`;

  content.innerHTML = `<div class="grid two">
    ${panel('ATS Score Distribution', columnChart(data.charts.score_distribution, { useBandColors: true }))}
    ${panel('Match Recommendation', donutChart(data.charts.recommendation_distribution,
      { useBandColors: true, centreLabel: 'scored' }))}
    ${panel('Experience Range', columnChart(data.charts.experience_distribution))}
    ${panel('Education Level', barChart(data.charts.education_distribution))}
    ${panel('Location', barChart(data.charts.location_distribution))}
    ${panel('Most Common Skills', barChart(data.charts.top_skills))}
    ${panel('Current Job Titles', barChart(data.charts.job_title_distribution))}
    ${panel('Industries', barChart(data.charts.industry_distribution))}
    ${panel('Institutions', barChart(data.charts.institution_distribution))}
    ${panel('Certifications', barChart(data.charts.certification_distribution))}
    ${panel('Workflow Status', donutChart(data.charts.status_distribution, { centreLabel: 'candidates' }))}
    ${panel('File Processing', donutChart(data.charts.processing_status, { centreLabel: 'files' }))}
  </div>
  <p class="small faint">${esc(data.disclaimer)}</p>`;
}

/* =============================================================== DUPLICATES */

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

/* ================================================================== EXPORTS */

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

/* ================================================================= SETTINGS */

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
