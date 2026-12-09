/* The analytics dashboard: the KPI row and the charts drawn from the current
   filters. The charts themselves are in charts.js. */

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
