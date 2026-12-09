/* Render the real frontend code with hostile input and print what it produced.

   The page is plain scripts sharing one global scope, with no build step and no
   module system, so there is nothing to import: the files are evaluated in a vm
   context exactly as the browser evaluates them, with stubs for the few browser
   objects they reach for. Every function exercised here is a string builder, so
   no DOM is needed to call it.

   Usage: node tests/frontend_harness.mjs <path-to-frontend/js>
   Prints one JSON object: { "case name": "<html>", ... } */
import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import vm from 'node:vm';

const jsDir = process.argv[2];

/* Nothing here is called while a file is merely being loaded; these exist so a
   reference at load time cannot throw. */
const inert = () => new Proxy(() => inert(), {
  get: () => inert(),
  set: () => true,
  apply: () => inert(),
});

const sandbox = {
  console,
  document: {
    getElementById: () => inert(),
    createElement: () => inert(),
    querySelector: () => inert(),
    querySelectorAll: () => [],
    addEventListener: () => {},
    documentElement: inert(),
    body: inert(),
  },
  window: { location: { hash: '' }, addEventListener: () => {}, setTimeout, clearTimeout },
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  fetch: () => Promise.reject(new Error('the harness makes no requests')),
  setTimeout,
  clearTimeout,
  URLSearchParams,
  encodeURIComponent,
  Intl,
};
sandbox.globalThis = sandbox;

const context = vm.createContext(sandbox);
/* The helpers, then every view file there is - found rather than listed, so a
   view added later is exercised without anyone remembering to come here. The
   shell (app.js) and the watcher (watch.js) are left out: they boot. */
const files = [
  'api.js',
  'charts.js',
  'candidate.js',
  ...readdirSync(jsDir).filter((name) => name.startsWith('view-') && name.endsWith('.js')).sort(),
];
for (const file of files) {
  vm.runInContext(readFileSync(join(jsDir, file), 'utf8'), context, { filename: file });
}

const run = (expression) => vm.runInContext(expression, context);

/* The payloads a candidate could put on their own CV. */
const PAYLOAD = '<img src=x onerror=alert(1)>';
const SCRIPT = '</td></tr><script>alert(2)</script>';
const ATTRIBUTE = '" onmouseover="alert(3)';
const JS_URL = 'javascript:alert(4)';

const candidate = {
  id: 1,
  email: `eve+${PAYLOAD}@example.com`,
  phone: `+47 ${PAYLOAD}`,
  linkedin: JS_URL,
  highest_qualification: PAYLOAD,
  skill_count: 2,
  skills: {
    programming_languages: [{ name: PAYLOAD, evidence: SCRIPT, proficiency: ATTRIBUTE }],
    languages: [{ name: 'Norwegian', evidence: null, proficiency: PAYLOAD }],
  },
  top_education: [{
    level: PAYLOAD,
    degree: SCRIPT,
    label: PAYLOAD,
    specialization: ATTRIBUTE,
    institution: PAYLOAD,
    full_label: SCRIPT,
  }],
};

/* A score where the job stated skills and experience and nothing else. The
   two unstated dimensions must not be drawn as a full meter worth no points. */
const sparseScore = {
  overall_score: 45,
  components: { skills: 45, experience: 100, industry: 100, certifications: 100 },
  weights: { skills: 58.3, experience: 41.7, industry: 0, certifications: 0 },
  breakdown: {
    components: {
      skills: { points: 26.25, explanation: 'Two of five matched.', applicable: true },
      experience: { points: 41.7, explanation: 'Meets the minimum.', applicable: true },
      industry: { points: 0, explanation: 'No industry requirement.', applicable: false },
      certifications: { points: 0, explanation: 'No certification required.', applicable: false },
    },
  },
  matched_requirements: [],
  missing_requirements: [],
};
vm.runInContext(`var sparseScore = ${JSON.stringify(sparseScore)};`, context);

vm.runInContext(`var hostile = ${JSON.stringify(candidate)};`, context);
vm.runInContext(`var payload = ${JSON.stringify(PAYLOAD)};`, context);
vm.runInContext(`var script = ${JSON.stringify(SCRIPT)};`, context);

const cases = {
  // The contract itself.
  esc: 'esc(payload)',
  esc_quotes: `esc('" \\' & < >')`,
  esc_null: 'esc(null)',

  // Chart labels: where a hostile skill name reached the dashboard.
  bar_chart: 'barChart([{ label: payload, count: 3 }])',
  column_chart: 'columnChart([{ label: script, count: 3 }])',
  donut_chart: 'donutChart([{ label: payload, count: 3 }])',
  no_data: 'noData(payload)',
  gauge: 'gauge(72, payload)',

  // The candidate profile.
  skills_card: 'skillsCard(hostile)',

  // The candidate table.
  contact_cell: 'contactCell(hostile)',
  education_cell: 'educationCell(hostile)',

  // Small shared builders.
  score_badge: 'scoreBadge(91)',
  recommendation_pill: 'recommendationPill(payload)',
  kpi_card: 'kpiCard(payload, script, payload)',
  kpi_card_linked: `kpiCard('Total', 4, null, false, { href: payload, go: script })`,
  empty_state: 'emptyState(payload, script)',
  meter: 'meter(50, payload)',
  meter_no_label: 'meter(50)',

  // A dimension the job asked nothing about.
  ats_card_sparse: 'atsCard(sparseScore)',

  // A scheme esc() cannot defend against, because it holds nothing to escape.
  safe_url_javascript: `safeUrl('javascript:alert(1)')`,
  safe_url_data: `safeUrl('data:text/html;base64,PHNjcmlwdD4=')`,
  safe_url_vbscript: `safeUrl('vbscript:msgbox(1)')`,
  safe_url_mixed_case: `safeUrl('JaVaScRiPt:alert(1)')`,
  safe_url_leading_space: `safeUrl('  javascript:alert(1)')`,
  safe_url_https: `safeUrl('https://www.linkedin.com/in/someone')`,
  safe_url_own_path: `safeUrl('/api/exports/download/report.xlsx')`,
};

const out = {};
for (const [name, expression] of Object.entries(cases)) {
  try {
    out[name] = String(run(expression));
  } catch (error) {
    out[name] = `HARNESS ERROR: ${error.message}`;
  }
}
process.stdout.write(JSON.stringify(out, null, 1));
