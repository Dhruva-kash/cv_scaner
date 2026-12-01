/* Candidate profile drawer: overview, summary, skills, history, evidence and
   the full ATS breakdown. */

function openDrawer(title, subtitle, bodyHtml) {
  closeDrawer();
  const overlay = document.createElement('div');
  overlay.className = 'overlay';
  overlay.id = 'drawer-overlay';
  overlay.innerHTML = `<div class="drawer">
    <div class="drawer-head">
      <div style="flex:1;min-width:0">
        <h3>${esc(title)}</h3>
        <div class="sub">${esc(subtitle)}</div>
      </div>
      <div id="drawer-actions" class="btn-row"></div>
      <button class="btn ghost" id="drawer-close" title="Close">&times;</button>
    </div>
    <div class="drawer-body" id="drawer-body">${bodyHtml}</div>
  </div>`;

  document.body.appendChild(overlay);
  document.body.style.overflow = 'hidden';

  overlay.addEventListener('click', (event) => { if (event.target === overlay) closeDrawer(); });
  document.getElementById('drawer-close').addEventListener('click', closeDrawer);
  document.addEventListener('keydown', escapeToClose);
}

function escapeToClose(event) {
  if (event.key === 'Escape') closeDrawer();
}

function closeDrawer() {
  const overlay = document.getElementById('drawer-overlay');
  if (overlay) overlay.remove();
  document.body.style.overflow = '';
  document.removeEventListener('keydown', escapeToClose);
}

async function openCandidate(candidateId) {
  openDrawer('Loading…', '', loading());
  try {
    const url = `/api/candidates/${candidateId}${state.jobId ? `?job_id=${state.jobId}` : ''}`;
    const candidate = await API.get(url);
    // The panel may have been closed while the profile was loading.
    if (document.getElementById('drawer-body')) paintCandidate(candidate);
  } catch (err) {
    const body = document.getElementById('drawer-body');
    if (body) body.innerHTML = `<div class="notice bad">${esc(err.message)}</div>`;
  }
}

function paintCandidate(c) {
  const o = c.overview;
  const ats = c.ats;

  document.querySelector('.drawer-head h3').textContent = o.name;
  document.querySelector('.drawer-head .sub').textContent =
    [o.current_job_title, o.current_company, o.location].filter(Boolean).join(' · ') || c.candidate_code;

  document.getElementById('drawer-actions').innerHTML = `
    <a class="btn sm" href="/api/candidates/${c.id}/cv" target="_blank" rel="noopener">Open original CV</a>
    <button class="btn sm ${o.is_shortlisted ? '' : 'primary'}" id="btn-shortlist">
      ${o.is_shortlisted ? 'Remove from shortlist' : 'Add to shortlist'}</button>
    <button class="btn sm danger" id="btn-remove-candidate"
      title="Remove this candidate and everything read from their CV">Remove CV</button>`;

  document.getElementById('drawer-body').innerHTML = `
    ${qualityBanner(c)}
    ${appliedBanner(c)}

    <div class="grid" style="grid-template-columns:auto 1fr;gap:20px;align-items:start;margin-bottom:18px">
      <div class="card" style="margin:0"><div class="card-body" style="text-align:center">
        ${gauge(o.ats_score)}
        <div style="margin-top:6px">${recommendationPill(o.recommendation)}</div>
      </div></div>

      <div class="card" style="margin:0"><div class="card-body">
        <dl class="kv">
          <dt>Candidate ID</dt><dd class="mono">${esc(c.candidate_code)}</dd>
          <dt>Email</dt><dd>${o.email
            ? `<a class="contact-link" href="mailto:${encodeURIComponent(o.email)}">${esc(o.email)}</a>`
            : '<span class="faint">Not found</span>'}</dd>
          <dt>Phone</dt><dd>${o.phone
            ? `<a class="contact-link" href="tel:${esc(String(o.phone).replace(/[^\d+]/g, ''))}">${esc(o.phone)}</a>`
            : '<span class="faint">Not found</span>'}</dd>
          <dt>LinkedIn</dt><dd>${o.linkedin
            ? `<a class="contact-link" href="${safeUrl(o.linkedin)}" target="_blank"
                 rel="noopener noreferrer">${esc(o.linkedin)}</a>`
            : '<span class="faint">Not found</span>'}</dd>
          ${o.portfolio ? `<dt>Portfolio</dt><dd><a class="contact-link" href="${safeUrl(o.portfolio)}"
            target="_blank" rel="noopener noreferrer">${esc(o.portfolio)}</a></dd>` : ''}
          <dt>Location</dt><dd>${esc(fmt.text(o.location, 'Not found'))}</dd>
          <dt>Total experience</dt><dd>${fmt.years(o.total_experience_years)}
            ${o.computed_experience_years !== null && o.computed_experience_years !== undefined
              ? `<span class="faint small">(calculated from employment dates)</span>` : ''}</dd>
          <dt>Relevant experience</dt><dd>${fmt.years(o.relevant_experience_years)}
            ${o.relevant_experience_years !== null && o.relevant_experience_years !== undefined
              ? `<span class="faint small">(roles in the candidate's main field)</span>` : ''}</dd>
          <dt>Seniority</dt><dd>${esc(fmt.text(o.seniority_level))}</dd>
          <dt>Education</dt><dd>${topEducationInline(c)}</dd>
          ${o.notice_period ? `<dt>Notice period</dt><dd>${esc(o.notice_period)}</dd>` : ''}
        </dl>
      </div></div>
    </div>

    ${workflowCard(c)}
    ${summaryCard(c)}
    ${ats ? atsCard(ats) : `<div class="notice info">
      This candidate has not been scored. Select a job description and run scoring.</div>`}
    ${skillsCard(c)}
    ${employmentCard(c)}
    ${educationCard(c)}
    ${certificationsCard(c)}
    ${strengthsCard(c)}
    ${evidenceCard(c)}
    ${provenanceCard(c)}`;

  document.getElementById('btn-shortlist').addEventListener('click', async (event) => {
    event.target.disabled = true;
    try {
      await API.put(`/api/candidates/${c.id}`, { is_shortlisted: !o.is_shortlisted });
      toast(o.is_shortlisted ? 'Removed from shortlist.' : 'Added to shortlist.', 'ok');
      openCandidate(c.id);
      if (state.view === 'candidates') loadCandidates();
    } catch (err) { notify(err); event.target.disabled = false; }
  });

  document.getElementById('btn-remove-candidate').addEventListener('click', async (event) => {
    if (!await confirmRemoval([o.name || c.candidate_code])) return;
    event.target.disabled = true;
    try {
      const result = await API.del(`/api/candidates/${c.id}`);
      state.selection.delete(c.id);
      closeDrawer();
      toast(result.message, 'ok', 9000);
      // Whichever page opened the profile, it must stop showing the candidate.
      if (state.view === 'candidates') loadCandidates(); else handleRoute();
    } catch (err) { notify(err); event.target.disabled = false; }
  });

  wireWorkflow(c);
  wireGapAnalysis(c);
  wireResummarise(c);
  wireCoverLetter(c);
}

/* One wording for every place a CV can be removed from.

   Asked in the page rather than with window.confirm: a browser that has been
   told to block this page's dialogs answers "no" silently, and the button then
   looks broken. */
function confirmRemoval(names) {
  const who = names.length === 1 ? esc(names[0]) : `${names.length} candidates`;
  const theirCv = names.length === 1 ? 'their CV' : 'their CVs';
  return askToConfirm({
    title: `Remove ${who}?`,
    body: `Everything read from ${theirCv} goes with them: details, scores, notes, the stored CV text `
      + 'and any cover letter.<br><br>The CV and cover letter files are <strong>deleted</strong> from the '
      + "application's CV folder. A file kept in a folder of your own is left where it is. A folder run "
      + 'will not add the candidate back; upload the CV again for that.',
    confirmLabel: names.length === 1 ? 'Remove CV' : `Remove ${names.length} CVs`,
  });
}

/* A yes/no question inside the page. Resolves true only on the confirm button. */
function askToConfirm({ title, body, confirmLabel = 'Confirm', cancelLabel = 'Cancel' }) {
  return new Promise((resolve) => {
    const wrap = document.createElement('div');
    wrap.className = 'modal-wrap';
    wrap.innerHTML = `<div class="modal" role="dialog" aria-modal="true">
      <div class="card-head"><h3>${title}</h3></div>
      <div class="card-body">
        <p style="margin-top:0">${body}</p>
        <div class="btn-row" style="justify-content:flex-end">
          <button class="btn ghost" data-answer="no">${esc(cancelLabel)}</button>
          <button class="btn danger" data-answer="yes">${esc(confirmLabel)}</button>
        </div>
      </div></div>`;

    const close = (answer) => {
      document.removeEventListener('keydown', onKey);
      wrap.remove();
      resolve(answer);
    };
    const onKey = (event) => {
      if (event.key === 'Escape') close(false);
      if (event.key === 'Enter') close(true);
    };

    wrap.addEventListener('click', (event) => { if (event.target === wrap) close(false); });
    wrap.querySelectorAll('[data-answer]').forEach((button) => {
      button.addEventListener('click', () => close(button.dataset.answer === 'yes'));
    });
    document.addEventListener('keydown', onKey);
    document.body.appendChild(wrap);
    wrap.querySelector('[data-answer="yes"]').focus();
  });
}

/* The role the candidate applied for, read from their cover letter. */
function appliedBanner(c) {
  const letter = c.cover_letter;
  const role = c.overview.position_applied;
  const company = c.overview.company_applied_to;
  if (!role && !letter) return '';

  const source = {
    text: 'quoted from the cover letter',
    cover_letter: 'from the cover letter',
    model: 'read from the cover letter by the local model',
  }[c.overview.position_applied_source] || 'from the cover letter';

  return `<div class="applied-banner">
    <span class="label">Applied for</span>
    <span class="role">${esc(role || company || 'Role not stated in the letter')}</span>
    <span class="small muted">${esc(role ? source
      : company ? 'the letter names this employer but no role'
      : 'the letter names no role')}</span>
    <div class="spacer" style="flex:1"></div>
    ${letter ? `<button class="btn sm" id="btn-view-letter">Read cover letter</button>` : ''}
  </div>
  ${letter && letter.summary ? `<p class="small muted" style="margin:-8px 0 16px">
    ${esc(letter.summary)}</p>` : ''}`;
}

/* Top two qualifications on one line each, highest first. */
function topEducationInline(c) {
  const rows = c.top_education || [];
  if (!rows.length) {
    return esc(fmt.text(c.overview.highest_qualification, 'Not found'));
  }
  return `<div class="edu-stack">${rows.map((e, index) => `
    <div class="edu-line ${index ? 'second' : ''}">
      <span class="lvl">${esc(e.level)}</span>
      <span>${esc(e.full_label)}</span>
    </div>`).join('')}</div>`;
}

function wireCoverLetter(c) {
  const button = document.getElementById('btn-view-letter');
  if (!button || !c.cover_letter) return;

  button.addEventListener('click', () => {
    const letter = c.cover_letter;
    const modal = document.createElement('div');
    modal.className = 'modal-wrap';
    modal.innerHTML = `<div class="modal">
      <div class="card-head"><h3>${esc(letter.filename)}</h3>
        <div class="spacer"></div>
        ${letter.position_applied
          ? `<span class="pill info">${esc(letter.position_applied)}</span>` : ''}
        <button class="btn sm ghost" id="letter-close">&times;</button></div>
      <div class="card-body">
        <pre class="mono small" style="white-space:pre-wrap;margin:0">${esc(letter.text)}</pre>
      </div></div>`;
    document.body.appendChild(modal);
    modal.addEventListener('click', (e) => { if (e.target === modal) modal.remove(); });
    modal.querySelector('#letter-close').addEventListener('click', () => modal.remove());
  });
}

function qualityBanner(c) {
  const warnings = c.quality_flags.filter((f) => f.severity === 'warning');
  const injection = (c.provenance.injection_flags || []).length;
  if (!warnings.length && !injection) return '';

  return `<div class="notice warn">
    <strong>Review these before relying on the extracted data.</strong>
    <ul style="margin:7px 0 0;padding-left:18px">
      ${warnings.map((f) => `<li>${esc(f.message)}</li>`).join('')}
    </ul>
  </div>`;
}

function workflowCard(c) {
  return `<div class="card"><div class="card-body">
    <div class="btn-row">
      <label class="small muted nowrap" for="status-select">Status</label>
      <select id="status-select" style="width:auto">
        ${state.statuses.map((s) => `<option value="${esc(s)}"
          ${s === c.overview.status ? 'selected' : ''}>${esc(s)}</option>`).join('')}
      </select>
      <span class="small muted">Recruiter notes</span>
      <div class="spacer" style="flex:1"></div>
      <button class="btn sm" id="btn-save-notes">Save notes</button>
    </div>
    <textarea id="notes" rows="3" style="margin-top:9px;font-family:var(--sans);font-size:13px"
      placeholder="Notes about this candidate…">${esc(c.recruiter_notes || '')}</textarea>
  </div></div>`;
}

function wireWorkflow(c) {
  document.getElementById('status-select').addEventListener('change', async (event) => {
    try {
      await API.put(`/api/candidates/${c.id}`, { status: event.target.value });
      toast(`Status set to ${event.target.value}.`, 'ok');
      if (state.view === 'candidates') loadCandidates();
    } catch (err) { notify(err); }
  });

  document.getElementById('btn-save-notes').addEventListener('click', async (event) => {
    event.target.disabled = true;
    try {
      await API.put(`/api/candidates/${c.id}`, { recruiter_notes: document.getElementById('notes').value });
      toast('Notes saved.', 'ok');
    } catch (err) { notify(err); } finally { event.target.disabled = false; }
  });
}

function wireResummarise(c) {
  const button = document.getElementById('btn-resummarise');
  if (!button) return;
  button.addEventListener('click', async () => {
    const host = document.getElementById('resummarise-result');
    button.disabled = true;
    host.innerHTML = loading('Asking the local model for a new summary…');
    try {
      await API.post(`/api/candidates/${c.id}/summary`);
      toast('Summary rewritten.', 'ok');
      openCandidate(c.id);
    } catch (err) {
      host.innerHTML = `<div class="notice warn">${esc(err.message)}</div>`;
      button.disabled = false;
    }
  });
}


function summaryCard(c) {
  const summary = c.summary.ai_summary || c.summary.professional_summary;
  const discarded = c.quality_flags.some((f) => f.code === 'summary_discarded');

  return `<div class="card">
    <div class="card-head"><h3>Professional summary</h3><div class="spacer"></div>
      ${c.summary.ai_summary ? '<span class="pill info">written by the local model from extracted facts</span>' : ''}
      ${c.summary.word_count ? `<span class="pill">${c.summary.word_count} words</span>` : ''}
      <button class="btn sm ghost" id="btn-resummarise">Rewrite</button>
    </div>
    <div class="card-body">
      ${discarded ? `<div class="notice warn">
        The model's summary was discarded because it named skills the CV does not contain.
        The extracted facts below are unaffected.</div>` : ''}
      ${summary ? `<p style="margin-top:0">${esc(summary)}</p>`
        : '<p class="muted mt0">No summary available.</p>'}
      ${c.summary.career_progression ? `<p class="small muted mb0">
        <strong>Career progression.</strong> ${esc(c.summary.career_progression)}</p>` : ''}
      <div id="resummarise-result"></div>
    </div></div>`;
}

function atsCard(ats) {
  const components = ats.components;
  const weights = ats.weights || {};
  const breakdown = ats.breakdown || {};
  const componentDetail = (breakdown.components || {});

  const rows = Object.entries(components).map(([name, value]) => {
    const detail = componentDetail[name] || {};
    // A dimension the job asked nothing about carries no weight. Its meter
    // would otherwise read a full hundred per cent beside nought points, which
    // looks like a strength rather than a question that was never put.
    const notScored = detail.applicable === false;
    return `<tr${notScored ? ' class="muted"' : ''}>
      <td class="cell-strong">${esc(name.charAt(0).toUpperCase() + name.slice(1))}</td>
      <td style="min-width:170px">${notScored
        ? '<span class="small muted">not scored</span>'
        : meter(value)}</td>
      <td class="num small muted">${notScored ? '&mdash;' : `${fmt.number(weights[name] || 0, 0)} pts`}</td>
      <td class="num cell-strong">${notScored ? '&mdash;' : fmt.number(detail.points || 0, 2)}</td>
      <td class="small muted">${esc(detail.explanation || '')}</td>
    </tr>`;
  }).join('');

  const matched = ats.matched_requirements || [];
  const missing = ats.missing_requirements || [];
  const extras = ats.additional_strengths || [];

  return `<div class="card">
    <div class="card-head"><h3>ATS breakdown</h3>
      <span class="badge-score ${fmt.scoreBand(ats.overall_score)}">${fmt.number(ats.overall_score)}</span>
      ${recommendationPill(ats.recommendation)}
      <div class="spacer"></div>
      ${ats.job_name ? `<span class="small muted">vs ${esc(ats.job_name)}</span>` : ''}
      <button class="btn sm" id="btn-gap">Explain the fit</button>
    </div>
    <div class="card-body">
      <div class="table-wrap"><table>
        <thead><tr><th>Dimension</th><th>Score</th><th class="num">Weight</th>
          <th class="num">Points</th><th>Why</th></tr></thead>
        <tbody>${rows}</tbody>
        <tfoot><tr>
          <td class="cell-strong">Total</td><td></td>
          <td class="num small muted">${fmt.number(Object.values(weights).reduce((a, b) => a + b, 0), 0)} pts</td>
          <td class="num cell-strong">${fmt.number(breakdown.total_points || ats.overall_score, 2)}</td>
          <td></td></tr></tfoot>
      </table></div>

      <div class="grid three" style="margin-top:16px">
        <div>
          <div class="section-title">Matched requirements (${matched.length})</div>
          ${matched.length ? matched.map((m) => `<span class="tag matched"
            title="${esc(m.evidence ? `evidenced by: ${m.evidence}` : '')}">${esc(m.requirement)}</span>`).join('')
            : '<p class="faint small">None matched.</p>'}
        </div>
        <div>
          <div class="section-title">Missing requirements (${missing.length})</div>
          ${missing.length ? missing.map((m) => `<span class="tag missing"
            title="${esc(m.detail || 'not found on the CV')}">${esc(m.requirement)}</span>`).join('')
            : '<p class="faint small">Nothing missing.</p>'}
        </div>
        <div>
          <div class="section-title">Additional strengths (${extras.length})</div>
          ${extras.length ? extras.slice(0, 20).map((s) => `<span class="tag extra">${esc(s)}</span>`).join('')
            : '<p class="faint small">Nothing beyond the requirements.</p>'}
        </div>
      </div>

      <div id="gap-result" style="margin-top:14px"></div>

      <p class="small faint" style="margin-bottom:0">
        ${esc(breakdown.fairness_note || '')}
        Calculated by engine ${esc(ats.engine_version)} on ${fmt.dateTime(ats.computed_at)}.
      </p>
    </div></div>`;
}

function wireGapAnalysis(c) {
  const button = document.getElementById('btn-gap');
  if (!button) return;
  button.addEventListener('click', async () => {
    const host = document.getElementById('gap-result');
    button.disabled = true;
    host.innerHTML = loading('Asking the local model to explain the fit…');
    try {
      const url = `/api/candidates/${c.id}/gap-analysis${state.jobId ? `?job_id=${state.jobId}` : ''}`;
      const result = await API.post(url);
      host.innerHTML = `<div class="notice info"><strong>Fit analysis.</strong>
        <p style="margin:6px 0 0">${esc(result.analysis)}</p></div>`;
    } catch (err) {
      host.innerHTML = `<div class="notice warn">${esc(err.message)}</div>`;
    } finally {
      button.disabled = false;
    }
  });
}

const CATEGORY_LABELS = {
  programming_languages: 'Programming languages',
  frameworks: 'Frameworks',
  databases: 'Databases',
  cloud: 'Cloud',
  tools: 'Software and tools',
  technical: 'Technical practices',
  domain: 'Business and sector knowledge',
  soft_skills: 'Working with people',
  languages: 'Spoken languages',
};

/* Technical and non-technical shown apart, because that is the split a recruiter
   reads first: what the person can operate, and what they know. */
const CATEGORY_GROUPS = [
  { label: 'Technical', keys: ['programming_languages', 'frameworks', 'databases', 'cloud', 'tools', 'technical'] },
  { label: 'Non-technical', keys: ['domain', 'soft_skills', 'languages'] },
];

function skillsCard(c) {
  const present = (key) => (c.skills[key] || []).length;
  const groups = CATEGORY_GROUPS
    .map((group) => ({ ...group, keys: group.keys.filter(present) }))
    .filter((group) => group.keys.length);

  if (!groups.length) {
    return `<div class="card"><div class="card-head"><h3>Skills</h3></div>
      <div class="card-body"><p class="muted mb0">No skills were extracted from this CV.</p></div></div>`;
  }

  const count = (group) => group.keys.reduce((sum, key) => sum + c.skills[key].length, 0);

  return `<div class="card">
    <div class="card-head"><h3>Skills</h3><div class="spacer"></div>
      <span class="small muted">${c.skill_count} in total</span></div>
    <div class="card-body">
      ${groups.map((group) => `<div class="skill-group">
        <div class="skill-group-head">${esc(group.label)}
          <span class="small faint">${count(group)}</span></div>
        ${group.keys.map((key) => `<div style="margin-bottom:11px">
          <div class="section-title" style="margin:0 0 5px">${esc(CATEGORY_LABELS[key])}</div>
          ${c.skills[key].map((skill) => `<span class="tag"
            title="${esc(skill.evidence ? `written on the CV as: ${skill.evidence}` : '')}">${esc(skill.name)}${skill.proficiency ? `<span class="faint"> ${esc(skill.proficiency)}</span>` : ''}</span>`).join('')}
        </div>`).join('')}
      </div>`).join('')}
    </div></div>`;
}

function employmentCard(c) {
  if (!c.employment.length) {
    return `<div class="card"><div class="card-head"><h3>Employment history</h3></div>
      <div class="card-body"><p class="muted mb0">No employment history was found.</p></div></div>`;
  }

  return `<div class="card">
    <div class="card-head"><h3>Employment history</h3></div>
    <div class="card-body"><div class="timeline">
      ${c.employment.map((role) => `<div class="timeline-item ${role.is_current ? 'current' : ''}">
        <div class="cell-strong">${esc(fmt.text(role.job_title, 'Role not stated'))}</div>
        <div class="muted">${esc(fmt.text(role.company, 'Employer not stated'))}
          ${role.location ? `<span class="faint">· ${esc(role.location)}</span>` : ''}</div>
        <div class="small faint" style="margin:2px 0 6px">
          ${esc(fmt.text(role.start_date, 'Start not stated'))} – ${esc(fmt.text(role.end_date, 'End not stated'))}
          ${role.duration_months ? `<span class="pill" style="margin-left:6px">${esc(role.duration)}</span>` : ''}
          ${role.is_current ? '<span class="pill info" style="margin-left:4px">current</span>' : ''}
          ${role.is_relevant === false
            ? '<span class="pill" style="margin-left:4px" title="Counted in total experience, not in relevant experience">outside main field</span>'
            : ''}
        </div>
        ${role.responsibilities.length ? `<ul class="small" style="margin:0 0 6px;padding-left:17px">
          ${role.responsibilities.map((r) => `<li>${esc(r)}</li>`).join('')}</ul>` : ''}
        ${role.achievements.length ? `<div class="small"><strong>Achievements.</strong>
          <ul style="margin:3px 0 0;padding-left:17px">
          ${role.achievements.map((a) => `<li>${esc(a)}</li>`).join('')}</ul></div>` : ''}
        ${role.evidence ? `<div class="evidence-quote" style="margin-top:6px">${esc(role.evidence)}</div>` : ''}
      </div>`).join('')}
    </div></div></div>`;
}

function educationCard(c) {
  if (!c.education.length) {
    return `<div class="card"><div class="card-head"><h3>Education</h3></div>
      <div class="card-body"><p class="muted mb0">No education was found on this CV.</p></div></div>`;
  }

  return `<div class="card">
    <div class="card-head"><h3>Education</h3></div>
    <div class="card-body tight"><div class="table-wrap"><table>
      <thead><tr><th>Qualification</th><th>Level</th><th>Specialization</th>
        <th>Institution</th><th class="num">Year</th></tr></thead>
      <tbody>${c.education.map((e) => `<tr>
        <td class="cell-strong">${esc(fmt.text(e.degree))}
          ${e.degree_normalized && e.degree_normalized !== e.degree
            ? `<div class="cell-sub">normalised: ${esc(e.degree_normalized)}</div>` : ''}</td>
        <td><span class="pill">${esc(fmt.text(e.qualification_level, 'Unknown'))}</span></td>
        <td>${esc(fmt.text(e.specialization))}</td>
        <td>${esc(fmt.text(e.institution))}</td>
        <td class="num">${esc(fmt.text(e.graduation_year))}</td>
      </tr>`).join('')}</tbody></table></div></div></div>`;
}

function certificationsCard(c) {
  if (!c.certifications.length) return '';
  return `<div class="card">
    <div class="card-head"><h3>Certifications</h3></div>
    <div class="card-body">${c.certifications.map((cert) => `
      <div style="margin-bottom:8px">
        <span class="cell-strong">${esc(cert.name)}</span>
        ${cert.issuer ? `<span class="muted"> · ${esc(cert.issuer)}</span>` : ''}
        ${cert.year ? `<span class="pill" style="margin-left:6px">${cert.year}</span>` : ''}
      </div>`).join('')}</div></div>`;
}

function strengthsCard(c) {
  if (!c.strengths.length && !c.gaps.length && !c.achievements.length && !c.industries.length) return '';

  const list = (title, items, className = '') => items.length ? `<div>
    <div class="section-title" style="margin-top:0">${esc(title)}</div>
    ${className
      ? items.map((item) => `<span class="tag ${className}">${esc(item)}</span>`).join('')
      : `<ul class="small" style="margin:0;padding-left:17px">${items.map((i) => `<li>${esc(i)}</li>`).join('')}</ul>`}
  </div>` : '';

  return `<div class="card">
    <div class="card-head"><h3>Strengths, gaps and achievements</h3></div>
    <div class="card-body"><div class="grid three">
      ${list('Key strengths', c.strengths)}
      ${list('Potential gaps', c.gaps)}
      ${list('Achievements', c.achievements)}
      ${list('Industries', c.industries, 'extra')}
    </div></div></div>`;
}

function evidenceCard(c) {
  if (!c.evidence.length) return '';
  return `<div class="card">
    <div class="card-head"><h3>Source evidence</h3><div class="spacer"></div>
      <button class="btn sm ghost" id="btn-view-text">View extracted CV text</button></div>
    <div class="card-body tight"><div class="table-wrap"><table>
      <thead><tr><th>Field</th><th>Value</th><th>Evidence from the CV</th>
        <th class="num">Confidence</th><th>Found in text</th></tr></thead>
      <tbody>${c.evidence.map((e) => `<tr>
        <td class="cell-strong small">${esc(e.field.replace(/_/g, ' '))}</td>
        <td class="small">${esc(fmt.text(e.value))}</td>
        <td class="small muted">${esc(fmt.text(e.evidence, ''))}</td>
        <td class="num small">${e.confidence === null || e.confidence === undefined
          ? '—' : `${(e.confidence * 100).toFixed(0)}%`}</td>
        <td>${e.verified_in_text === true ? '<span class="pill ok">verified</span>'
          : e.verified_in_text === false ? '<span class="pill warn">not located</span>'
          : '<span class="faint small">—</span>'}</td>
      </tr>`).join('')}</tbody></table></div>
      <div class="card-body">
        <p class="small faint mb0">
          "Verified" means the quoted fragment was located in the extracted CV text.
          "Not located" means it could not be found, so treat that value with care.
        </p>
      </div>
    </div></div>`;
}

function provenanceCard(c) {
  const p = c.provenance;
  const s = c.source;
  return `<div class="card">
    <div class="card-head"><h3>Where this data came from</h3></div>
    <div class="card-body">
      <dl class="kv small">
        <dt>Source file</dt><dd class="mono">${esc(fmt.text(s.filename))}</dd>
        <dt>Location on disk</dt><dd class="mono" style="word-break:break-all">${esc(fmt.text(s.path))}</dd>
        <dt>Read as</dt><dd>${esc(fmt.text(s.extraction_method))}
          ${s.is_scanned ? '<span class="pill warn">scanned, read with OCR</span>' : ''}</dd>
        <dt>Size</dt><dd>${s.pages ? `${s.pages} page(s), ` : ''}${fmt.int(s.characters)} characters of text</dd>
        <dt>Extracted by</dt><dd class="mono">${esc(fmt.text(p.extraction_model))} (schema ${esc(fmt.text(p.extraction_version))})</dd>
        <dt>Mean confidence</dt><dd>${p.extraction_confidence === null || p.extraction_confidence === undefined
          ? 'Not reported' : `${(p.extraction_confidence * 100).toFixed(0)}%`}</dd>
        <dt>Processed</dt><dd>${fmt.dateTime(p.created_at)}</dd>
      </dl>
      ${(s.parse_warnings || []).length ? `<div class="notice warn" style="margin-top:11px">
        ${s.parse_warnings.map((w) => `<div>${esc(w)}</div>`).join('')}</div>` : ''}
      ${(p.injection_flags || []).length ? `<div class="notice bad" style="margin-top:11px">
        <strong>This CV contained ${p.injection_flags.length} passage(s) written to influence an
        automated screener.</strong> They were removed before the model saw the document and had
        no effect on the score. Open the original CV to see what was written.</div>` : ''}
      ${(c.duplicates || []).length ? `<div class="notice warn" style="margin-top:11px">
        <strong>Possible duplicate.</strong> This candidate resembles
        ${c.duplicates.length} other record(s).
        <a href="#duplicates" style="margin-left:5px">Review duplicates</a></div>` : ''}
    </div></div>`;
}

/* Wire the "view extracted text" button after each paint. */
document.addEventListener('click', async (event) => {
  const button = event.target.closest('#btn-view-text');
  if (!button) return;

  const overlay = document.getElementById('drawer-overlay');
  if (!overlay) return;
  const match = /\/api\/candidates\/(\d+)\/cv/.exec(
    (overlay.querySelector('#drawer-actions a') || {}).getAttribute
      ? overlay.querySelector('#drawer-actions a').getAttribute('href') : '');
  if (!match) return;

  button.disabled = true;
  try {
    const data = await API.get(`/api/candidates/${match[1]}/text`);
    const modal = document.createElement('div');
    modal.className = 'modal-wrap';
    modal.innerHTML = `<div class="modal">
      <div class="card-head"><h3>${esc(data.filename)}</h3>
        <div class="spacer"></div>
        <span class="small muted">${fmt.int(data.characters)} characters, read as ${esc(data.extraction_method)}</span>
        <button class="btn sm ghost" id="modal-close">&times;</button></div>
      <div class="card-body">
        <pre class="mono small" style="white-space:pre-wrap;margin:0">${esc(data.text)}</pre>
      </div></div>`;
    document.body.appendChild(modal);
    modal.addEventListener('click', (e) => { if (e.target === modal) modal.remove(); });
    modal.querySelector('#modal-close').addEventListener('click', () => modal.remove());
  } catch (err) {
    notify(err);
  } finally {
    button.disabled = false;
  }
});
