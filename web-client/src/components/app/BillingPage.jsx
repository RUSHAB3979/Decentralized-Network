import React, { useEffect, useState } from 'react';
import { fetchStatement } from '../../services/sessionApi';
import StatementView from './StatementView';

export default function BillingPage() {
  const [statement, setStatement] = useState(null);
  const [error, setError] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    const load = () => fetchStatement(controller.signal)
      .then((next) => { setStatement(next); setError(''); })
      .catch((failure) => { if (!controller.signal.aborted) setError(failure.message); });
    load();
    const timer = setInterval(load, 20_000);
    return () => { controller.abort(); clearInterval(timer); };
  }, []);

  return (
    <div className="mx-auto max-w-[1320px] px-4 py-6 sm:px-7 lg:py-8">
      <h1 className="display text-[clamp(1.8rem,3.4vw,2.6rem)]">Usage and billing</h1>
      <p className="mt-3 max-w-2xl text-lg leading-relaxed text-slate-300">What your work used and what it cost. No card is connected and no real money moves.</p>
      {error && <p role="alert" className="mt-5 rounded-2xl bg-red-950 p-4 text-base text-red-100">{error}</p>}
      {!statement && !error && <p role="status" className="mt-6 text-base text-slate-300">Loading…</p>}
      {statement && <div className="mt-6"><StatementView statement={statement} balanceLabel="Balance" empty="Nothing yet. Charges appear when a job or session finishes." /></div>}
    </div>
  );
}
