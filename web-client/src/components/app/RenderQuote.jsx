import React, { useEffect, useState } from 'react';
import { LoaderCircle } from 'lucide-react';
import { createQuote, listRenderJobs } from '../../services/renderApi';
import { formatMicros, formatRenderDate } from './renderJobUi';

const TYPED = 'typed';

// The parent drops the quote when the number of frames changes, because the
// server refuses a quote for a job of another size.
export default function RenderQuote({ frameCount, quote, onQuote, disabled }) {
  const [basis, setBasis] = useState(TYPED);
  const [seconds, setSeconds] = useState('');
  const [samples, setSamples] = useState([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    let mounted = true;
    // Only a convenience: without the list, a time can still be typed.
    listRenderJobs().then(({ jobs }) => {
      if (mounted) setSamples(jobs.filter((job) => job.engine !== 'ffmpeg' && job.status === 'completed').slice(0, 20));
    }).catch(() => {});
    return () => { mounted = false; };
  }, []);

  const ask = async () => {
    setBusy(true);
    setError('');
    try {
      onQuote(await createQuote({
        frame_count: frameCount,
        ...(basis === TYPED ? { seconds_per_frame: Number(seconds) } : { sample_job_id: basis }),
      }));
    } catch (requestError) {
      onQuote(null);
      setError(requestError.message);
    } finally {
      setBusy(false);
    }
  };
  const change = (setter) => (event) => { setter(event.target.value); onQuote(null); setError(''); };

  return (
    <div className="mt-5 rounded-lg border border-white/12 bg-ink-950 p-4">
      <h3 className="text-sm font-medium text-slate-200">Get a price first</h3>
      <p className="mt-1 text-[13px] leading-5 text-slate-400">Render one frame to find out how long it takes. Your own PC gives a rough idea.</p>
      {samples.length > 0 && (
        <label className="app-field mt-4"><span>Base it on</span>
          <select value={basis} onChange={change(setBasis)}>
            <option value={TYPED}>A time I type in</option>
            {samples.map((job) => <option key={job.job_id} value={job.job_id}>{`${job.source_name ? `${job.source_name}: ` : ''}${job.frame_count} ${job.engine} frame${job.frame_count === 1 ? '' : 's'}, ${formatRenderDate(job.created_at)}`}</option>)}
          </select>
        </label>
      )}
      {basis === TYPED && (
        <label className="app-field mt-4"><span>Seconds per frame</span><input type="number" min="0.1" max="21600" step="any" inputMode="decimal" value={seconds} onChange={change(setSeconds)} /></label>
      )}
      <button type="button" onClick={ask} disabled={disabled || busy || (basis === TYPED && !(Number(seconds) > 0))} className="mt-4 inline-flex w-full items-center justify-center gap-2 rounded-lg border border-white/20 px-4 py-2.5 text-sm font-semibold text-slate-200 hover:text-white disabled:cursor-not-allowed disabled:opacity-40">
        {busy && <LoaderCircle className="h-3.5 w-3.5 animate-spin" />} Get a quote
      </button>
      <div aria-live="polite">
        {error && <p className="mt-3 text-[13px] leading-5 text-red-200">{error}</p>}
        {quote && (
          <dl className="mt-4 space-y-2 text-sm">
            <div className="flex justify-between gap-4"><dt className="text-slate-400">Estimate</dt><dd className="font-mono text-slate-200">{formatMicros(quote.estimate_micros)}</dd></div>
            <div className="flex justify-between gap-4"><dt className="text-slate-400">Never more than</dt><dd className="font-mono text-slate-200">{formatMicros(quote.max_micros)}</dd></div>
            <div className="flex justify-between gap-4"><dt className="text-slate-400">Price held until</dt><dd className="text-right text-slate-300">{formatRenderDate(quote.expires_at)}</dd></div>
          </dl>
        )}
        {quote && <p className="mt-3 text-[13px] leading-5 text-slate-400">If the job reaches the maximum it stops, and you keep the frames that finished.</p>}
      </div>
    </div>
  );
}
