import { AlertCircle, ArrowDown, ArrowUpRight, CircleDashed, Clock3, LoaderCircle, LockKeyhole } from 'lucide-react';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { ApiError, isAccessError, type Metric, type RunControl } from './api';
import type { Resource } from './resources';

const integer = new Intl.NumberFormat('en');
const decimal = new Intl.NumberFormat('en', { maximumFractionDigits: 2 });
const timestamp = new Intl.DateTimeFormat('en', { dateStyle: 'medium', timeStyle: 'medium' });

export const count = (value: number | null | undefined) => value == null ? '—' : integer.format(value);
export const measurement = (value: number | null) => value == null ? '—' : decimal.format(value);
export function title(value: string) {
  return value.toLowerCase().replaceAll(/[_-]/g, ' ').replace(/^./, (first) => first.toUpperCase());
}
export function formatTime(value: number | null | undefined) {
  if (value == null || !Number.isFinite(value) || Math.abs(value) > 8.64e12) return 'Unavailable';
  return timestamp.format(value * 1_000);
}

export function PageHeading({ section, title: heading, description, actions }: {
  section: string; title: string; description: string; actions?: ReactNode;
}) {
  return <header className="page-heading">
    <div><p className="eyebrow page-section">{section}</p><h1>{heading}</h1><p className="description">{description}</p></div>
    {actions && <div className="row heading-actions">{actions}</div>}
  </header>;
}

export function Panel({ title: heading, subtitle, actions, children, className = '' }: {
  title: string; subtitle?: string; actions?: ReactNode; children: ReactNode; className?: string;
}) {
  return <section className={`panel ${className}`}>
    <header className="panel-heading">
      <div><h2>{heading}</h2>{subtitle && <p>{subtitle}</p>}</div>
      {actions}
    </header>
    {children}
  </section>;
}

export function Status({ value }: { value: string }) {
  return <span className={`status status-${value.toLowerCase().replaceAll(/[^a-z0-9]+/g, '-')}`}>
    <span className="status-dot" aria-hidden="true" />{title(value)}
  </span>;
}

export function Empty({ title: heading, text, action, icon }: { title: string; text?: string; action?: ReactNode; icon?: ReactNode }) {
  return <div className="empty">
    <span className="empty-icon" aria-hidden="true">{icon ?? <CircleDashed size={21} strokeWidth={1.6} />}</span>
    <strong>{heading}</strong>
    {text && <p>{text}</p>}
    {action}
  </div>;
}

export function ResourceNotice({ resource, empty, text, openSettings }: {
  resource: Resource<unknown>; empty: string; text?: string; openSettings?: () => void;
}) {
  if (resource.error) {
    if (isAccessError(resource.error)) {
      return <Empty icon={<LockKeyhole size={20} />} title="Operator access required" text="Connect an operator token in Settings to read this data."
        action={openSettings && <button className="subtle" onClick={openSettings}>Open Settings <ArrowUpRight size={14} /></button>} />;
    }
    if (resource.error instanceof ApiError && [404, 501].includes(resource.error.status)) {
      return <Empty title="Data source unavailable" text="The connected API cannot provide this view." />;
    }
    return <Empty icon={<AlertCircle size={20} />} title="Could not load data" text="Check the local API connection, then refresh the view." />;
  }
  if (resource.pending) return <div role="status" className="inline-loading"><LoaderCircle size={16} className="spinner" /> Loading data</div>;
  return <Empty title={empty} text={text} />;
}

export function FieldList({ entries }: { entries: [string, ReactNode][] }) {
  return <dl className="fields">{entries.map(([key, value]) => <div key={key}><dt>{key}</dt><dd>{value}</dd></div>)}</dl>;
}

export function RunFacts({ run }: { run: RunControl }) {
  return <FieldList entries={[
    ['Run ID', <code>{run.id}</code>],
    ...(run.mode === 'synthetic-fixtures' ? [['Mode', 'Synthetic fixtures'] as [string, ReactNode]] : []),
    ['State', <Status value={run.state} />],
    ['Revision', <code>{count(run.revision)}</code>],
    ['Admission', run.admission_open ? 'Open' : 'Closed'],
    ['Deadline', run.deadline == null ? 'Unset' : formatTime(run.deadline)],
    ['Clock', run.clock_reliable ? 'Reliable' : 'Unreliable'],
    ['Manifest', <code className="digest" title={run.manifest_hash}>{run.manifest_hash}</code>],
  ]} />;
}

export function MetricStrip({ entries }: { entries: { label: string; value: ReactNode; detail: string }[] }) {
  return <div className="metric-strip">{entries.map((item) => <div className="metric-tile" key={item.label}>
    <div className="eyebrow">{item.label}</div><div className="metric-value">{item.value}</div><p>{item.detail}</p>
  </div>)}</div>;
}

function MetricCanvas({ points }: { points: Metric[] }) {
  const ref = useRef<HTMLCanvasElement>(null);
  const first = points[0];
  const label = title(first.metric);
  const known = points.filter(({ value }) => value !== null && Number.isFinite(value));

  useEffect(() => {
    const canvas = ref.current;
    if (!canvas || !known.length) return;
    const styleRoot = canvas;
    function draw() {
      if (!canvas) return;
      const { width, height } = canvas.getBoundingClientRect();
      if (width <= 0 || height <= 0) return;
      const ratio = window.devicePixelRatio || 1;
      canvas.width = width * ratio;
      canvas.height = height * ratio;
      const ctx = canvas.getContext('2d');
      if (!ctx) return;
      const values = known.map((point) => point.value!);
      const low = Math.min(...values);
      const high = Math.max(...values);
      const range = high - low;
      const timeRange = points[points.length - 1].ts - first.ts;
      const margin = 12;
      const style = getComputedStyle(styleRoot);
      ctx.scale(ratio, ratio);
      const heightRange = height - 2 * margin;
      ctx.strokeStyle = style.getPropertyValue('--line');
      ctx.lineWidth = 1;
      for (let row = 0; row <= 3; row += 1) {
        const y = margin + heightRange * row / 3;
        ctx.beginPath(); ctx.moveTo(margin, y); ctx.lineTo(width - margin, y); ctx.stroke();
      }
      const accent = style.getPropertyValue('--accent');
      const shade = style.getPropertyValue('--muted');
      let previous: { x: number; y: number; quality: Metric['quality'] } | null = null;
      for (const point of points) {
        if (point.value === null || !Number.isFinite(point.value)) { previous = null; continue; }
        const x = timeRange ? margin + (point.ts - first.ts) / timeRange * (width - 2 * margin) : width / 2;
        const y = range ? margin + (high - point.value) / range * heightRange : height / 2;
        const observed = point.quality === 'observed';
        if (previous) {
          const observedSegment = observed && previous.quality === 'observed';
          ctx.setLineDash(observedSegment ? [] : [4, 4]);
          ctx.strokeStyle = observedSegment ? accent : shade;
          ctx.lineWidth = 2;
          ctx.beginPath(); ctx.moveTo(previous.x, previous.y); ctx.lineTo(x, y); ctx.stroke();
        }
        ctx.setLineDash([]);
        ctx.fillStyle = observed ? accent : shade;
        ctx.beginPath(); ctx.arc(x, y, 3, 0, Math.PI * 2); ctx.fill();
        previous = { x, y, quality: point.quality };
      }
    }
    const size = new ResizeObserver(draw);
    size.observe(canvas);
    const theme = new MutationObserver(draw);
    theme.observe(document.documentElement, { attributeFilter: ['data-theme', 'class'] });
    draw();
    return () => { size.disconnect(); theme.disconnect(); };
  });

  if (!known.length) return <Empty title="Values unavailable" text="The source reported no numeric values in this series." />;
  return <figure className="metric-chart">
    <figcaption>{label}<span>{first.unit}</span></figcaption>
    <canvas ref={ref} role="img" aria-label={`${label} over time. Exact samples are listed below.`} />
    <div className="chart-times"><span>{formatTime(first.ts)}</span><span>{formatTime(points[points.length - 1].ts)}</span></div>
  </figure>;
}

function seriesId(sample: Metric) {
  return JSON.stringify([sample.metric, sample.scope, sample.worker_id, sample.unit, sample.source]);
}

export function MetricSeries({ samples, compact = false }: { samples: Metric[]; compact?: boolean }) {
  const [selected, setSelected] = useState('');
  const series = new Map<string, Metric[]>();
  for (const point of samples) {
    if (!Number.isFinite(point.ts)) continue;
    const id = seriesId(point);
    if (!series.has(id)) series.set(id, []);
    series.get(id)!.push(point);
  }
  const active = series.has(selected) ? selected : series.keys().next().value;
  const points = active ? series.get(active)!.sort((left, right) => left.ts - right.ts).slice(-200) : [];
  if (!points.length) return <Empty icon={<Clock3 size={21} />} title="No telemetry recorded" text="Measurements will appear when the connected run publishes them." />;
  return <>
    {series.size > 1 && <div className="panel-controls"><label>Series <select value={active} onChange={(event) => setSelected(event.target.value)}>
      {[...series].map(([key, [item]]) => <option value={key} key={key}>{title(item.metric)} · {item.worker_id ?? item.scope} · {item.source}</option>)}
    </select></label></div>}
    <MetricCanvas points={points} />
    {compact ? <div className="caption">{points.length} {points.length === 1 ? 'sample' : 'samples'} · {points[points.length - 1].source}</div> :
      <details className="metric-details"><summary>Measurement samples <ArrowDown size={14} /></summary>
        <div className="table-scroll"><table><thead><tr><th>Time</th><th>Value</th><th>Quality</th><th>Source</th></tr></thead><tbody>
          {[...points].reverse().map((point, index) => <tr key={`${point.ts}-${index}`}><td>{formatTime(point.ts)}</td><td className="numbers">{measurement(point.value)} {point.value === null ? '' : point.unit}</td><td><Status value={point.quality} /></td><td>{point.source}</td></tr>)}
        </tbody></table></div>
      </details>}
  </>;
}
