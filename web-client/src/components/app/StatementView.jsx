import React from 'react';
import { formatDuration, formatMoney } from '../../services/sessionApi';

const WORK = { inference: 'Model APIs', render: 'Rendering', session: 'Live sessions', deployment: 'Your own models' };
const ENTRY = {
  customer_charge: ['Charge', -1], customer_refund: ['Refund', 1], credit_grant: ['Test credit added', 1],
  provider_earning: ['Earned', 1], provider_reversal: ['Taken back after a refund', -1],
};
const units = ({ line, units: count }) => {
  if (count == null) return '';
  if (line === 'second') return formatDuration(count);
  if (line === 'gpu_ms') return `${(count / 1000).toFixed(1)} s of GPU time`;
  return `${count.toLocaleString()} ${line.replace('_', ' ')}${count === 1 ? '' : 's'}`;
};

/** A balance, totals per kind of work, and the entries behind them. */
export default function StatementView({ statement, balanceLabel, empty }) {
  const totals = Object.entries(statement.totals);
  return (
    <>
      <dl className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <div className="rounded-3xl bg-white p-6 text-ink-950">
          <dt className="text-[15px] font-medium">{balanceLabel}</dt>
          <dd className="mt-3 font-display text-3xl font-semibold tabular-nums">{formatMoney(statement.balance_micros)}</dd>
          <p className="mt-2 text-sm">Test credits, not real money</p>
        </div>
        {totals.map(([kind, micros]) => (
          <div key={kind} className="rounded-3xl bg-ink-850 p-6">
            <dt className="text-[15px] font-medium text-slate-200">{WORK[kind] ?? kind}</dt>
            <dd className="mt-3 font-display text-2xl font-semibold tabular-nums">{formatMoney(micros)}</dd>
          </div>
        ))}
      </dl>
      <section className="mt-4 rounded-3xl bg-ink-900 p-6 sm:p-7">
        <h2 className="text-xl font-bold tracking-tight">Every entry</h2>
        <p className="mt-1 text-sm text-slate-400">The newest 100. Entries are never edited; a correction is a new entry.</p>
        {!statement.entries.length && <p className="mt-5 text-base text-slate-200">{empty}</p>}
        <ul className="mt-3 divide-y divide-white/12">
          {statement.entries.map((entry) => {
            const [label, sign] = ENTRY[entry.entry_type] ?? [entry.entry_type, 1];
            return (
              <li key={`${entry.work_kind}:${entry.work_id}:${entry.line}:${entry.entry_type}`} className="flex flex-wrap items-center justify-between gap-x-6 gap-y-1 py-4">
                <div className="min-w-0">
                  <p className="text-base font-semibold">{label}{WORK[entry.work_kind] ? `, ${WORK[entry.work_kind].toLowerCase()}` : ''}</p>
                  <p className="mt-0.5 wrap-anywhere text-sm text-slate-400">{[new Date(entry.created_at).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }), units(entry), entry.note].filter(Boolean).join('. ')}</p>
                </div>
                <p className={`text-base font-semibold tabular-nums ${sign > 0 ? 'text-emerald-300' : 'text-white'}`}>{sign > 0 ? '+' : '−'}{formatMoney(entry.amount_micros)}</p>
              </li>
            );
          })}
        </ul>
      </section>
    </>
  );
}
