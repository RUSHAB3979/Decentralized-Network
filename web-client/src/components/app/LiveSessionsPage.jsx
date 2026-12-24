import React, { useCallback, useEffect, useState } from 'react';
import { ArrowRight, Gamepad2, MonitorUp, Play } from 'lucide-react';
import { createSession, endReason, formatDuration, formatMoney, isOver, listSessions, listTitles } from '../../services/sessionApi';
import { canPlay } from '../../services/streamClient';

const COPY = {
  game: {
    icon: Gamepad2, heading: 'Play on someone else’s graphics card',
    body: 'The game runs on a provider’s PC. You get the picture and sound, and your keys and mouse go back to it.',
    none: 'No games are approved yet', noun: 'game',
  },
  workstation: {
    icon: MonitorUp, heading: 'Work on a remote GPU',
    body: 'A creative application runs on a provider’s PC and streams to this page. Your files are not saved between sessions.',
    none: 'No applications are approved yet', noun: 'application',
  },
};
const LENGTHS = [15, 30, 60, 120, 240];
const STATE = { queued: 'Waiting for a machine', connecting: 'Connecting', live: 'Live now', ending: 'Closing' };

function TitleCard({ title, minutes, onStart, busy, blocked }) {
  const free = title.hosts_ready;
  return (
    <li className={`flex flex-col rounded-3xl p-6 sm:p-7 ${title.kind === 'test' ? 'bg-white text-ink-950' : 'bg-ink-850 text-white'}`}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <h3 className="text-2xl font-bold tracking-tight">{title.name}</h3>
        {title.status === 'conditional' && <span className="rounded-full bg-amber-200 px-3 py-1 text-[13px] font-semibold text-ink-950">Internal demo</span>}
      </div>
      <p className="mt-1 text-[15px] opacity-80">{title.publisher}</p>
      <p className="mt-4 text-base leading-relaxed">{title.summary}</p>
      <div className="mt-auto flex flex-wrap items-end justify-between gap-4 pt-7">
        <div className="text-[15px]">
          <p className="font-semibold tabular-nums">Up to {formatMoney(Math.floor((title.price_micros_per_hour * minutes) / 60))}</p>
          <p className="mt-0.5 opacity-80">{free ? `${free} ${free === 1 ? 'machine' : 'machines'} free` : 'No machine free now'}</p>
        </div>
        <button type="button" disabled={busy || blocked} onClick={() => onStart(title)} className="btn-coral disabled:opacity-50"><Play className="h-4 w-4" fill="currentColor" />{busy ? 'Starting…' : 'Start'}</button>
      </div>
    </li>
  );
}

export default function LiveSessionsPage({ kind, onNavigate }) {
  const copy = COPY[kind];
  const [titles, setTitles] = useState(null);
  const [sessions, setSessions] = useState([]);
  const [error, setError] = useState('');
  const [startError, setStartError] = useState('');
  const [minutes, setMinutes] = useState(30);
  const [starting, setStarting] = useState(null);
  const playable = canPlay();

  const load = useCallback(async (signal) => {
    try {
      const [nextTitles, nextSessions] = await Promise.all([listTitles(signal), listSessions(signal)]);
      setTitles(nextTitles.filter((title) => title.kind === kind || title.kind === 'test'));
      setSessions(nextSessions.filter((session) => session.kind === kind || session.kind === 'test'));
      setError('');
    } catch (failure) {
      if (!signal.aborted) setError(failure.message);
    }
  }, [kind]);

  useEffect(() => {
    const controller = new AbortController();
    load(controller.signal);
    const timer = setInterval(() => load(controller.signal), 10_000);
    return () => { controller.abort(); clearInterval(timer); };
  }, [load]);

  const start = async (title) => {
    setStarting(title.title_id);
    setStartError('');
    try {
      const session = await createSession(title.title_id, minutes);
      onNavigate(`/app/sessions/${session.session_id}`);
    } catch (failure) {
      setStartError(failure.message);
      setStarting(null);
    }
  };

  const open = sessions.find((session) => !isOver(session));
  const past = sessions.filter(isOver).slice(0, 8);
  const Icon = copy.icon;

  return (
    <div className="mx-auto max-w-[1320px] px-4 py-6 sm:px-7 lg:py-8">
      <section className="rounded-3xl bg-cobalt-500 px-6 py-9 text-white sm:px-10 sm:py-12">
        <Icon className="h-11 w-11" strokeWidth={1.6} />
        <h1 className="display mt-6 max-w-3xl text-[clamp(1.8rem,3.4vw,2.8rem)]">{copy.heading}</h1>
        <p className="mt-4 max-w-2xl text-lg leading-relaxed text-white/90">{copy.body}</p>
        <p className="mt-5 text-[15px] font-medium">Pilot accounts only. Prices are test credits, not real money.</p>
      </section>

      {open && (
        <button type="button" onClick={() => onNavigate(`/app/sessions/${open.session_id}`)} className="mt-4 flex w-full flex-wrap items-center justify-between gap-3 rounded-3xl bg-coral-500 p-6 text-left text-ink-950 transition-colors hover:bg-coral-400">
          <span><span className="block text-xl font-bold">{open.title_name}</span><span className="mt-1 block text-base">{STATE[open.state]}</span></span>
          <span className="inline-flex items-center gap-2 text-base font-semibold">Return to it <ArrowRight className="h-5 w-5" /></span>
        </button>
      )}

      {!playable && <p role="alert" className="mt-4 rounded-2xl bg-amber-200 p-4 text-base font-medium text-ink-950">This browser cannot play H.264 video, which sessions use. Chrome, Edge, Brave and Safari can.</p>}
      {error && <p role="alert" className="mt-4 rounded-2xl bg-red-950 p-4 text-base text-red-100">{error}</p>}

      <section className="mt-8">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <h2 className="text-2xl font-bold tracking-tight">Choose what to run</h2>
          <label className="flex items-center gap-3 text-[15px] font-medium text-slate-200">
            End after
            <select value={minutes} onChange={(event) => setMinutes(Number(event.target.value))} className="h-11 rounded-full border border-white/20 bg-ink-900 px-4 text-[15px] text-white">
              {LENGTHS.map((length) => <option key={length} value={length}>{length < 60 ? `${length} minutes` : `${length / 60} ${length === 60 ? 'hour' : 'hours'}`}</option>)}
            </select>
          </label>
        </div>
        {startError && <p role="alert" className="mt-4 rounded-2xl bg-red-950 p-4 text-base text-red-100">{startError}</p>}
        {!titles && !error && <p role="status" className="mt-5 text-base text-slate-300">Loading…</p>}
        {titles && (
          <ul className="mt-5 grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            {titles.map((title) => <TitleCard key={title.title_id} title={title} minutes={minutes} onStart={start} busy={starting === title.title_id} blocked={Boolean(starting || open || !playable)} />)}
            {!titles.some((title) => title.kind === kind) && (
              <li className="flex flex-col rounded-3xl border-2 border-dashed border-white/20 p-6 sm:p-7">
                <h3 className="text-xl font-bold">{copy.none}</h3>
                <p className="mt-3 text-base leading-relaxed text-slate-300">A {copy.noun} appears here once its owner’s permission is on record and a provider has it installed. Until then you can check your connection with the stream test.</p>
              </li>
            )}
          </ul>
        )}
      </section>

      {!!past.length && (
        <section className="mt-8 rounded-3xl bg-ink-900 p-6 sm:p-7">
          <h2 className="text-xl font-bold tracking-tight">Earlier sessions</h2>
          <ul className="mt-3 divide-y divide-white/12">
            {past.map((session) => (
              <li key={session.session_id} className="flex flex-wrap items-center justify-between gap-x-6 gap-y-1 py-4">
                <div><p className="text-base font-semibold">{session.title_name}</p><p className="mt-0.5 text-sm text-slate-400">{new Date(session.created_at).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })}. {endReason(session.end_reason)}</p></div>
                <p className="text-[15px] tabular-nums text-slate-200">{formatDuration(session.billable_seconds)} · {formatMoney(session.cost_micros)}</p>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
