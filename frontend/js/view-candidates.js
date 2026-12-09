/* The candidate table: the filter panel, natural-language search, the rows
   themselves, and what the toolbar does to the ones that are ticked.

   The largest view, and the one that renders candidate-supplied text most: every
   value interpolated below goes through esc() or safeUrl(), and no handler is
   written as an attribute, because the content security policy would refuse to
   run it. tests/test_frontend_escaping.py holds both of those contracts.

   doExport() lives in view-exports.js; candidate.js calls loadCandidates(). */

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
