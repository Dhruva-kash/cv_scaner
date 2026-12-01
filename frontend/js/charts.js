/* Inline SVG charts.

   Written by hand rather than pulled from a CDN: this application must work
   with no network access at all, and the chart needs here are simple. */

const CHART_PALETTE = [
  '#2b6cb0', '#3b9c73', '#c9863b', '#8a5cb8', '#c1566b',
  '#2f8f9d', '#a3762f', '#5f6f8a', '#7a9b3f', '#b4577f',
];

function chartColor(index) {
  return CHART_PALETTE[index % CHART_PALETTE.length];
}

/* Score bands get meaning-carrying colours; everything else cycles. */
function bandColor(label) {
  const text = String(label).toLowerCase();
  if (text.startsWith('90') || text.includes('strong match') || text.includes('excellent')) return '#217a4b';
  if (text.startsWith('80') || text.includes('recommended')) return '#2b6cb0';
  if (text.startsWith('70') || text.includes('consider') || text.includes('moderate')) return '#c9863b';
  if (text.startsWith('below') || text.startsWith('60') || text.includes('low')) return '#b02a2a';
  return null;
}

function noData(message = 'No data yet') {
  return `<div class="empty" style="padding:28px"><p class="small">${esc(message)}</p></div>`;
}

/* Horizontal bars: the right shape when labels are words rather than dates. */
function barChart(series, options = {}) {
  const data = (series || []).filter((d) => d && d.count > 0);
  if (!data.length) return noData(options.emptyMessage);

  const rowHeight = options.rowHeight || 26;
  const labelWidth = options.labelWidth || 132;
  const width = options.width || 560;
  const barArea = width - labelWidth - 56;
  const height = data.length * rowHeight + 12;
  const max = Math.max(...data.map((d) => d.count), 1);

  const rows = data.map((item, index) => {
    const y = index * rowHeight + 6;
    const barWidth = Math.max(2, (item.count / max) * barArea);
    const fill = options.useBandColors ? (bandColor(item.label) || chartColor(index)) : chartColor(index);
    const label = String(item.label);
    const shown = label.length > 20 ? `${label.slice(0, 19)}…` : label;

    return `<g>
      <title>${esc(label)}: ${item.count}</title>
      <text x="${labelWidth - 8}" y="${y + 13}" text-anchor="end" font-size="11.5"
            fill="var(--text-muted)" font-family="inherit">${esc(shown)}</text>
      <rect x="${labelWidth}" y="${y + 3}" width="${barWidth}" height="${rowHeight - 11}"
            rx="3" fill="${fill}" opacity="0.88"></rect>
      <text x="${labelWidth + barWidth + 7}" y="${y + 13}" font-size="11.5"
            fill="var(--text)" font-family="inherit"
            font-variant-numeric="tabular-nums">${item.count}</text>
    </g>`;
  }).join('');

  return `<div class="chart-box"><svg viewBox="0 0 ${width} ${height}" width="100%"
    height="${height}" role="img" aria-label="${esc(options.title || 'Bar chart')}">${rows}</svg></div>`;
}

/* Vertical columns: used where the categories have a natural order. */
function columnChart(series, options = {}) {
  const data = (series || []).filter((d) => d);
  const total = data.reduce((sum, d) => sum + (d.count || 0), 0);
  if (!total) return noData(options.emptyMessage);

  const width = options.width || 520;
  const height = options.height || 210;
  const padBottom = 40;
  const padTop = 16;
  const padLeft = 34;
  const plotHeight = height - padBottom - padTop;
  const slot = (width - padLeft - 12) / data.length;
  const barWidth = Math.min(56, slot * 0.62);
  const max = Math.max(...data.map((d) => d.count), 1);

  const gridLines = [0, 0.5, 1].map((fraction) => {
    const y = padTop + plotHeight * (1 - fraction);
    return `<line x1="${padLeft}" y1="${y}" x2="${width - 8}" y2="${y}"
      stroke="var(--border)" stroke-width="1"></line>
      <text x="${padLeft - 6}" y="${y + 4}" text-anchor="end" font-size="10"
      fill="var(--text-faint)" font-family="inherit">${Math.round(max * fraction)}</text>`;
  }).join('');

  const columns = data.map((item, index) => {
    const value = item.count || 0;
    const barHeight = max ? (value / max) * plotHeight : 0;
    const x = padLeft + index * slot + (slot - barWidth) / 2;
    const y = padTop + plotHeight - barHeight;
    const fill = options.useBandColors ? (bandColor(item.label) || chartColor(index)) : chartColor(index);
    const label = String(item.label);
    const shown = label.length > 11 ? `${label.slice(0, 10)}…` : label;

    return `<g>
      <title>${esc(label)}: ${value}</title>
      ${barHeight > 0 ? `<rect x="${x}" y="${y}" width="${barWidth}" height="${barHeight}"
        rx="3" fill="${fill}" opacity="0.88"></rect>` : ''}
      <text x="${x + barWidth / 2}" y="${y - 5}" text-anchor="middle" font-size="11"
        fill="var(--text)" font-family="inherit" font-variant-numeric="tabular-nums"
        font-weight="600">${value || ''}</text>
      <text x="${x + barWidth / 2}" y="${height - 20}" text-anchor="middle" font-size="10.5"
        fill="var(--text-muted)" font-family="inherit">${esc(shown)}</text>
    </g>`;
  }).join('');

  return `<div class="chart-box"><svg viewBox="0 0 ${width} ${height}" width="100%"
    height="${height}" role="img" aria-label="${esc(options.title || 'Column chart')}">
    ${gridLines}${columns}</svg></div>`;
}

/* Donut plus legend. A legend is required: colour alone is not an accessible label. */
function donutChart(series, options = {}) {
  const data = (series || []).filter((d) => d && d.count > 0);
  const total = data.reduce((sum, d) => sum + d.count, 0);
  if (!total) return noData(options.emptyMessage);

  const size = options.size || 168;
  const radius = size / 2 - 6;
  const inner = radius * 0.58;
  const centre = size / 2;

  let angle = -Math.PI / 2;
  const slices = data.map((item, index) => {
    const fraction = item.count / total;
    const sweep = fraction * Math.PI * 2;
    const end = angle + sweep;
    const large = sweep > Math.PI ? 1 : 0;
    const fill = options.useBandColors ? (bandColor(item.label) || chartColor(index)) : chartColor(index);

    const path = fraction >= 0.9999
      // A single full-circle slice cannot be drawn as one arc.
      ? `M ${centre} ${centre - radius} A ${radius} ${radius} 0 1 1 ${centre - 0.01} ${centre - radius}
         L ${centre - 0.01} ${centre - inner} A ${inner} ${inner} 0 1 0 ${centre} ${centre - inner} Z`
      : `M ${centre + radius * Math.cos(angle)} ${centre + radius * Math.sin(angle)}
         A ${radius} ${radius} 0 ${large} 1 ${centre + radius * Math.cos(end)} ${centre + radius * Math.sin(end)}
         L ${centre + inner * Math.cos(end)} ${centre + inner * Math.sin(end)}
         A ${inner} ${inner} 0 ${large} 0 ${centre + inner * Math.cos(angle)} ${centre + inner * Math.sin(angle)} Z`;

    angle = end;
    return `<path d="${path}" fill="${fill}" opacity="0.9">
      <title>${esc(item.label)}: ${item.count} (${(fraction * 100).toFixed(0)}%)</title></path>`;
  }).join('');

  const legend = data.map((item, index) => {
    const fill = options.useBandColors ? (bandColor(item.label) || chartColor(index)) : chartColor(index);
    return `<div style="display:flex;align-items:center;gap:7px;font-size:12px;margin-bottom:4px">
      <span style="width:9px;height:9px;border-radius:2px;background:${fill};flex:0 0 9px"></span>
      <span class="truncate" style="flex:1">${esc(item.label)}</span>
      <span class="muted" style="font-variant-numeric:tabular-nums">${item.count}</span>
    </div>`;
  }).join('');

  return `<div style="display:flex;gap:18px;align-items:center;flex-wrap:wrap">
    <svg viewBox="0 0 ${size} ${size}" width="${size}" height="${size}" role="img"
      aria-label="${esc(options.title || 'Donut chart')}">
      ${slices}
      <text x="${centre}" y="${centre - 2}" text-anchor="middle" font-size="19" font-weight="650"
        fill="var(--text)" font-family="inherit">${total}</text>
      <text x="${centre}" y="${centre + 13}" text-anchor="middle" font-size="10"
        fill="var(--text-muted)" font-family="inherit">${esc(options.centreLabel || 'total')}</text>
    </svg>
    <div style="flex:1;min-width:150px">${legend}</div>
  </div>`;
}

/* Small radial gauge for a single score on the candidate profile. */
function gauge(score, label = 'ATS Score') {
  const size = 128;
  const radius = 52;
  const centre = size / 2;
  const value = Math.max(0, Math.min(100, Number(score) || 0));
  const circumference = 2 * Math.PI * radius;
  const filled = (value / 100) * circumference;
  const colour = fmt.scoreColor(score);

  return `<svg viewBox="0 0 ${size} ${size}" width="${size}" height="${size}" role="img"
    aria-label="${esc(label)}: ${fmt.number(score)} out of 100">
    <circle cx="${centre}" cy="${centre}" r="${radius}" fill="none"
      stroke="var(--border)" stroke-width="9"></circle>
    <circle cx="${centre}" cy="${centre}" r="${radius}" fill="none" stroke="${colour}"
      stroke-width="9" stroke-linecap="round"
      stroke-dasharray="${filled} ${circumference}"
      transform="rotate(-90 ${centre} ${centre})"></circle>
    <text x="${centre}" y="${centre + 3}" text-anchor="middle" font-size="25" font-weight="670"
      fill="var(--text)" font-family="inherit">${score === null || score === undefined ? '—' : fmt.number(score)}</text>
    <text x="${centre}" y="${centre + 20}" text-anchor="middle" font-size="10"
      fill="var(--text-muted)" font-family="inherit">out of 100</text>
  </svg>`;
}
