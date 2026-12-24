import React, { useCallback, useEffect, useState } from 'react';
import { LoaderCircle, Play, Square, TriangleAlert } from 'lucide-react';
import { listCatalog, listDeployments, startDeployment, stopDeployment } from '../../services/deploymentApi';
import { formatBytes, formatMicros, formatRenderDate } from './renderJobUi';

const LIMITS = [[15, '15 minutes'], [60, '1 hour'], [240, '4 hours'], [480, '8 hours'], [1440, '24 hours']];
const OPEN = ['waiting', 'downloading', 'loading', 'ready', 'stopping'];

const STATES = {
  waiting: ['Looking for a machine', 'Nothing is charged until the model is ready.'],
  downloading: ['Downloading the model', 'Nothing is charged until the model is ready.'],
  loading: ['Loading the model', 'Nothing is charged until the model is ready.'],
  ready: ['Ready', 'Requests for this model go to this machine only.'],
  stopping: ['Stopping', 'Charging has stopped. The machine is cleaning up.'],
};
const REASONS = {
  stopped: 'You stopped it.',
  time_limit: 'It reached its time limit.',
  no_machine: 'No machine was free for 10 minutes. Try again later.',
  could_not_start: 'Three machines tried and could not run it. Try a smaller model.',
  model_changed: 'The publisher changed this model after it was reviewed, so it was not run. It needs a new review.',
};

const minutes = (seconds) => (seconds < 60 ? `${seconds} s` : `${Math.floor(seconds / 60)} min`);

function Deployment({ item, onStop, busy }) {
  const [title, note] = STATES[item.state] ?? ['Ended', REASONS[item.end_reason] ?? 'It ended.'];
  const open = OPEN.includes(item.state);
  return (
    <li className="rounded-xl border border-white/12 bg-ink-900 p-5">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <p className="wrap-anywhere text-base font-semibold text-slate-100">{item.model}</p>
          <p className={`mt-1 text-sm font-medium ${item.state === 'ready' ? 'text-emerald-300' : open ? 'text-amber-300' : 'text-slate-300'}`} role={open ? 'status' : undefined}>
            {title}{item.state === 'downloading' ? `, ${item.percent}%` : ''}
          </p>
          <p className="mt-1 text-sm leading-6 text-slate-400">{note}</p>
        </div>
        {open && item.state !== 'stopping' && (
          <button type="button" disabled={busy} onClick={() => onStop(item)} aria-label={`Stop ${item.model}`} className="inline-flex items-center gap-2 rounded-lg border border-white/12 px-4 py-2.5 text-sm text-slate-300 hover:border-red-300/30 hover:text-red-200 disabled:opacity-40">
            <Square className="h-3.5 w-3.5" /> Stop
          </button>
        )}
      </div>
      {item.state === 'downloading' && (
        <div className="mt-4 h-2 overflow-hidden rounded-full bg-white/[0.08]" role="progressbar" aria-label="Download" aria-valuemin="0" aria-valuemax="100" aria-valuenow={item.percent}>
          <div className="h-full rounded-full bg-cyan-300" style={{ width: `${item.percent}%` }} />
        </div>
      )}
      <p className="mt-4 text-sm text-slate-400">
        {minutes(item.billable_seconds)} of {minutes(item.max_minutes * 60)} used · {formatMicros(item.cost_micros)} · started {formatRenderDate(item.created_at)}
        {item.machines_used > 1 ? ` · moved to another machine ${item.machines_used - 1 === 1 ? 'once' : `${item.machines_used - 1} times`}` : ''}
      </p>
    </li>
  );
}

export default function ModelDeployments() {
  const [catalog, setCatalog] = useState(null);
  const [items, setItems] = useState(null);
  const [model, setModel] = useState('');
  const [limit, setLimit] = useState(60);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [stale, setStale] = useState('');

  const load = useCallback(() => Promise.all([listCatalog(), listDeployments()]).then(([models, mine]) => {
    setCatalog(models);
    setItems(mine);
    setModel((current) => (models.some((entry) => entry.model === current) ? current : models[0]?.model ?? ''));
    setStale('');
  }).catch((requestError) => setStale(requestError.message)), []);

  const moving = items?.some((item) => OPEN.includes(item.state));
  useEffect(() => {
    load();
    const timer = window.setInterval(load, moving ? 4000 : 20_000);
    return () => window.clearInterval(timer);
  }, [load, moving]);

  const act = async (work) => {
    setBusy(true);
    setError('');
    try {
      await work();
      await load();
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setBusy(false);
    }
  };

  const chosen = catalog?.find((entry) => entry.model === model);
  const problem = error || stale;

  return (
    <div className="grid gap-5 xl:grid-cols-[360px_minmax(0,1fr)] xl:items-start">
      <form onSubmit={(event) => { event.preventDefault(); act(() => startDeployment(model, limit)); }} className="rounded-xl border border-white/12 bg-ink-900 p-5 sm:p-6">
        <h2 className="text-base font-semibold text-slate-100">Run a model on your own machine</h2>
        <p className="mt-2 text-sm leading-6 text-slate-400">One machine serves only you. You pay for the time it is ready, not by the token.</p>
        {catalog?.length === 0 && <p className="mt-5 text-sm leading-6 text-amber-200">No models have been reviewed yet.</p>}
        {catalog?.length > 0 && (
          <>
            <label className="app-field mt-5 block"><span>Model</span>
              <select value={model} onChange={(event) => setModel(event.target.value)}>
                {catalog.map((entry) => <option key={entry.model} value={entry.model}>{entry.model}</option>)}
              </select>
            </label>
            <label className="app-field mt-4 block"><span>Stop after</span>
              <select value={limit} onChange={(event) => setLimit(Number(event.target.value))}>
                {LIMITS.map(([value, label]) => <option key={value} value={value}>{label} of use</option>)}
              </select>
            </label>
            {chosen && (
              <dl className="mt-5 grid gap-2 text-sm">
                {[
                  ['Machines free now', chosen.machines_ready || 'None'],
                  ['Download', formatBytes(chosen.size_bytes)],
                  ['Graphics memory', chosen.min_vram_mb ? `${Math.ceil(chosen.min_vram_mb / 1000)} GB or more` : 'Not needed'],
                  ['Licence', chosen.licence],
                  ['Price', `${formatMicros(chosen.price_micros_per_hour)} an hour`],
                  ['Most you can pay', formatMicros(Math.ceil((chosen.price_micros_per_hour * limit) / 60))],
                ].map(([label, value]) => (
                  <div key={label} className="flex justify-between gap-4"><dt className="text-slate-400">{label}</dt><dd className="text-right text-slate-200">{value}</dd></div>
                ))}
              </dl>
            )}
            <button type="submit" disabled={busy || !model} className="mt-5 flex w-full items-center justify-center gap-2 rounded-lg bg-coral-500 px-4 py-3 text-sm font-semibold text-ink-950 hover:bg-coral-400 disabled:opacity-40">
              {busy ? <LoaderCircle className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />} Start
            </button>
          </>
        )}
      </form>
      <section aria-label="Your models">
        {problem && (
          <div role="alert" className="mb-4 flex items-start gap-3 rounded-xl border border-red-300/20 bg-red-300/[0.04] p-4 text-sm leading-5 text-red-200">
            <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0 text-red-300" /><span>{problem}</span>
          </div>
        )}
        {!items && !problem && <p className="p-8 text-center text-sm text-slate-400">Loading…</p>}
        {items?.length === 0 && <p className="rounded-xl border border-dashed border-white/[0.12] p-8 text-center text-sm leading-6 text-slate-400">You are not running a model. Start one, then use it with your API key like any other.</p>}
        {items?.length > 0 && <ul className="grid gap-3">{items.map((item) => <Deployment key={item.deployment_id} item={item} busy={busy} onStop={(target) => act(() => stopDeployment(target.deployment_id))} />)}</ul>}
      </section>
    </div>
  );
}
