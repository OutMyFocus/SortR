// Plain functions with no React Native in them, so the tests can run them with Node.
// They turn SortR's answers (GET /api/machine/sort, /api/machine/health, /api/home)
// into what the panel shows.

export type Tone = 'idle' | 'good' | 'warn' | 'bad';

export interface SortStatus {
  running?: boolean;
  done?: string | null;
  waiting?: { kind?: string; name?: string; message?: string } | null;
  warning?: string | null;
  counts?: Record<string, number>;
  tally?: { bin: number; label: string; cards: number }[];
  value?: number;
  started_at?: number;
  cards?: unknown[];
  error?: string;
}

export interface Headline {
  title: string;
  detail: string;
  tone: Tone;
}

/** Cleans up what the person typed as the server: adds https:// and drops a trailing slash. */
export function cleanServer(text: string): string {
  let s = (text || '').trim();
  if (!s) return '';
  if (!/^https?:\/\//i.test(s)) {
    // a LAN address like 10.0.0.247:5000 has no HTTPS
    s = (/^\d{1,3}(\.\d{1,3}){3}(:\d+)?/.test(s) ? 'http://' : 'https://') + s;
  }
  return s.replace(/\/+$/, '');
}

/** What the big status box says. `offline` is the error text when SortR didn't answer. */
export function headline(status: SortStatus | null, offline?: string | null): Headline {
  if (offline) return { title: 'Can\'t reach SortR', detail: offline, tone: 'bad' };
  if (!status) return { title: 'Loading…', detail: '', tone: 'idle' };
  if (status.error) return { title: 'Sorter not ready', detail: status.error, tone: 'bad' };
  const sorted = cardsSorted(status);
  if (status.waiting) {
    const w = status.waiting;
    const what = w.kind === 'full' ? 'A bin is full' : 'A card needs you';
    return { title: what, detail: w.message || w.name || 'Choose below what to do with it', tone: 'warn' };
  }
  if (status.running) {
    return { title: 'Sorting', detail: `${sorted} card${sorted === 1 ? '' : 's'} so far`, tone: 'good' };
  }
  if (status.done) return { title: 'Stopped', detail: status.done, tone: 'idle' };
  return { title: 'Ready', detail: 'Load the hopper and press Start', tone: 'idle' };
}

/** Cards that went into a bin this run. */
export function cardsSorted(status: SortStatus | null): number {
  return (status?.tally || []).reduce((n, t) => n + (t.cards || 0), 0);
}

/** Money in Canadian dollars, like the website. */
export function money(value: number | null | undefined): string {
  const v = Number(value || 0);
  return 'CA$' + v.toLocaleString('en-CA', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

/** "12 min" style run time. */
export function runTime(startedAt: number | undefined, now: number = Date.now() / 1000): string {
  if (!startedAt) return '';
  const s = Math.max(0, Math.round(now - startedAt));
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} min`;
  return `${Math.floor(m / 60)} h ${m % 60} min`;
}

/** The read results of this run, in the order the panel lists them. */
export function countRows(status: SortStatus | null): { label: string; n: number }[] {
  const c = status?.counts || {};
  const rows = [
    { label: 'Saved', n: c.saved || 0 },
    { label: 'Unsure', n: c.unsure || 0 },
    { label: 'Unread', n: c.unknown || 0 },
    { label: 'Jams', n: (c.stuck || 0) + (c.double || 0) },
  ];
  return rows;
}

/**
 * Whether something new needs the person's attention since the last check, so the panel
 * buzzes once and not on every refresh.
 */
export function alertKey(status: SortStatus | null): string | null {
  if (!status) return null;
  if (status.waiting) return 'wait:' + (status.waiting.kind || '') + ':' + (status.waiting.name || '');
  if (status.warning) return 'warn:' + status.warning;
  return null;
}

export interface HealthSummary {
  overall: string;
  lines: string[];
}

/** The top problems from GET /api/machine/health, at most `max`. */
export function healthSummary(health: any, max = 3): HealthSummary {
  if (!health) return { overall: 'unknown', lines: [] };
  const problems: { text: string }[] = Array.isArray(health.problems) ? health.problems : [];
  const lines = problems.slice(0, max).map(p => p.text);
  const t = health.pi?.temperature_c;
  if (typeof t === 'number') lines.unshift(`Pi ${t.toFixed(0)} °C`);
  return { overall: health.overall || 'unknown', lines };
}
