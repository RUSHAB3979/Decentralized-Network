import React, { useCallback, useEffect, useRef, useState } from 'react';
import { ArrowLeft, Gauge, LoaderCircle, Maximize2, MousePointer2, RotateCcw, Square, TriangleAlert, Volume2, VolumeX } from 'lucide-react';
import {
  endReason, endSession, formatDuration, formatMoney, getSession, isOver, pingSession, takeFirstConnection,
} from '../../services/sessionApi';
import { StreamClient } from '../../services/streamClient';

const PING_MS = 4000;
const TOOL = 'inline-flex min-h-11 items-center gap-2 rounded-full bg-ink-800 px-4 text-sm font-semibold text-white transition-colors hover:bg-cobalt-600 disabled:opacity-50';

const WAITING = {
  queued: ['Finding a machine', 'This stops by itself after two minutes if none is free.'],
  connecting: ['Starting on the host', 'The application is starting and the connection is being set up.'],
  ending: ['Closing the session', 'The host is stopping the application.'],
};

const Figure = ({ label, value }) => (
  <div>
    <dt className="text-[13px] text-slate-400">{label}</dt>
    <dd className="mt-0.5 font-display text-lg font-semibold tabular-nums">{value}</dd>
  </div>
);

const Summary = ({ session, onNavigate, home }) => (
  <section className="rounded-3xl bg-ink-900 p-7 sm:p-10">
    <h1 className="display text-[clamp(1.6rem,3vw,2.3rem)]">{session.title_name} has ended</h1>
    <p className="mt-3 text-lg text-slate-200">{endReason(session.end_reason)}</p>
    <dl className="mt-8 grid max-w-md grid-cols-2 gap-6">
      <Figure label="Connected time" value={formatDuration(session.billable_seconds)} />
      <Figure label="Cost, test credits" value={formatMoney(session.cost_micros)} />
    </dl>
    <div className="mt-8 flex flex-wrap gap-3">
      <button type="button" onClick={() => onNavigate(home)} className="btn-coral">Start another</button>
      <button type="button" onClick={() => onNavigate('/app/billing')} className="btn-line">See billing</button>
    </div>
  </section>
);

function padText(pad, hostPads) {
  if (pad === 'unknown') return 'Your controller has a layout this browser does not know, so it cannot be used here.';
  if (pad === 'ready' && !hostPads) return 'Your controller is connected, but this host does not support controllers. Use the mouse and keyboard.';
  if (pad === 'ready') return 'Controller connected. The Guide button is not sent.';
  return hostPads ? 'To use a controller, connect it and press a button on it.' : 'This host does not support controllers.';
}

export default function SessionStage({ sessionId, onNavigate }) {
  const [session, setSession] = useState(null);
  const [error, setError] = useState('');
  // Kept apart from `error`, which the next successful check-in clears.
  const [streamError, setStreamError] = useState('');
  const [connection, setConnection] = useState('new');
  const [stats, setStats] = useState(null);
  const [hostInFront, setHostInFront] = useState(true);
  const [hostPads, setHostPads] = useState(true);
  const [pad, setPad] = useState(null);
  const [muted, setMuted] = useState(false);
  const [showStats, setShowStats] = useState(false);
  const [delay, setDelay] = useState(null);
  const [locked, setLocked] = useState(false);
  const [busy, setBusy] = useState(false);
  // Changing this rebuilds the connection from nothing.
  const [attempt, setAttempt] = useState(0);
  const video = useRef(null);
  const frame = useRef(null);
  const client = useRef(null);

  const play = useCallback((stream) => {
    const element = video.current;
    if (!element) return;
    if (element.srcObject !== stream) element.srcObject = stream;
    element.play().catch(() => {
      // Browsers refuse sound until the page has been clicked, as after a
      // reload. A silent picture with a button beats a black one.
      element.muted = true;
      setMuted(true);
      element.play().catch(() => {});
    });
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    let timer;
    let detach = () => {};

    const start = async () => {
      // Only this reply carries relay credentials.
      const full = await getSession(sessionId, signal);
      if (signal.aborted || !['connecting', 'live'].includes(full.state) || client.current) return;
      const fresh = attempt === 0 && takeFirstConnection(sessionId);
      client.current = new StreamClient({
        session: full, fresh, onStream: play, onStats: setStats, onError: setStreamError,
        onConnection: setConnection, onPad: setPad,
        onHost: (host) => { setHostInFront(host.front); setHostPads(Boolean(host.pad)); },
      });
      detach = client.current.attach(video.current);
    };

    const beat = async () => {
      let next = PING_MS;
      try {
        const live = client.current;
        const view = await pingSession(sessionId, {
          connected: Boolean(live?.playing), ...(live?.stats ? { stats: live.stats } : {}),
        }, signal);
        setSession(view);
        setError('');
        if (isOver(view)) {
          client.current?.close();
          client.current = null;
          return;
        }
        if (['connecting', 'live'].includes(view.state) && !client.current) await start();
        if (view.state !== 'live') next = 1500;
      } catch (failure) {
        if (signal.aborted) return;
        setError(failure.status === 404 ? 'This session does not exist.' : failure.message);
        if (failure.status === 404 || failure.status === 401) return;
      }
      if (!signal.aborted) timer = setTimeout(beat, next);
    };

    beat();
    return () => {
      controller.abort();
      clearTimeout(timer);
      detach();
      client.current?.close();
      client.current = null;
    };
  }, [sessionId, attempt, play]);

  useEffect(() => {
    const change = () => setLocked(document.pointerLockElement === video.current);
    document.addEventListener('pointerlockchange', change);
    return () => document.removeEventListener('pointerlockchange', change);
  }, []);

  const stop = async () => {
    setBusy(true);
    try {
      client.current?.releaseAll();
      setSession(await endSession(sessionId));
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  };

  const reconnect = () => {
    setConnection('new');
    setStats(null);
    setStreamError('');
    setAttempt((value) => value + 1);
  };

  const fullscreen = async () => {
    if (document.fullscreenElement) await document.exitFullscreen();
    else {
      await frame.current.requestFullscreen();
      // Lets games use Escape. Holding it still leaves full screen.
      await navigator.keyboard?.lock?.().catch(() => {});
    }
    video.current?.focus();
  };

  const measureDelay = async () => {
    setBusy(true);
    try {
      const result = await client.current.measureDelay(video.current);
      setDelay(result);
      client.current.stats = { ...client.current.stats, input_delay_ms: result };
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  };

  const home = session?.kind === 'workstation' ? '/app/workstations' : '/app/gaming';
  const waiting = session ? WAITING[session.state] : ['Opening the session', ''];
  const dropped = session?.state === 'live' && ['failed', 'disconnected', 'closed'].includes(connection);
  const showing = session?.state === 'live' && !dropped;

  return (
    <div className="mx-auto max-w-[1480px] px-4 py-6 sm:px-7">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <button type="button" onClick={() => onNavigate(home)} className="inline-flex min-h-11 items-center gap-2 text-[15px] font-medium text-slate-300 hover:text-white"><ArrowLeft className="h-4 w-4" /> All sessions</button>
        {session && !isOver(session) && (
          <p className="text-[15px] text-slate-200">
            <span className="font-bold text-white">{session.title_name}</span>
            <span className="ml-3 tabular-nums">{formatDuration(session.billable_seconds)} of {session.max_minutes} min</span>
            <span className="ml-3 tabular-nums">{formatMoney(session.cost_micros)}</span>
          </p>
        )}
      </div>

      {(error || streamError) && <p role="alert" className="mt-3 flex items-start gap-2 rounded-2xl bg-red-950 p-4 text-[15px] text-red-100"><TriangleAlert className="mt-0.5 h-5 w-5 shrink-0" />{error || `The stream could not be shown here. ${streamError}`}</p>}

      {session && isOver(session) ? <div className="mt-4"><Summary session={session} onNavigate={onNavigate} home={home} /></div> : (
        <>
          <div ref={frame} className="relative mt-4 aspect-video max-h-[calc(100vh-13rem)] w-full overflow-hidden rounded-3xl bg-black">
            <video ref={video} tabIndex={0} playsInline muted={muted} aria-label="Live picture from the host. Click to send mouse and keys." className="h-full w-full object-contain outline-hidden focus-visible:outline-2" />
            {!showing && (
              <div className="absolute inset-0 grid place-items-center bg-ink-900 p-6 text-center" role="status">
                {dropped ? (
                  <div><p className="text-2xl font-bold">The connection dropped</p><p className="mt-2 text-base text-slate-300">The session stays open for about 25 seconds.</p><button type="button" onClick={reconnect} className="btn-coral mt-6"><RotateCcw className="h-4 w-4" /> Reconnect</button></div>
                ) : (
                  <div><LoaderCircle className="mx-auto h-10 w-10 animate-spin text-coral-500 motion-reduce:animate-none" /><p className="mt-5 text-2xl font-bold">{waiting?.[0]}</p><p className="mt-2 max-w-md text-base text-slate-300">{waiting?.[1]}</p></div>
                )}
              </div>
            )}
            {showing && !hostInFront && <p role="status" className="absolute inset-x-4 top-4 mx-auto max-w-xl rounded-2xl bg-amber-200 p-3 text-center text-[15px] font-semibold text-ink-950">Another window is in front on the host, so keys are not sent. Click the picture to bring it back.</p>}
            {showing && showStats && stats && (
              <dl className="pointer-events-none absolute left-4 top-4 grid grid-cols-2 gap-x-6 gap-y-3 rounded-2xl bg-ink-950/90 p-4">
                <Figure label="Picture" value={stats.width ? `${stats.width}×${stats.height}` : '…'} />
                <Figure label="Frames" value={`${Math.round(stats.fps)}/s`} />
                <Figure label="Bitrate" value={`${(stats.bitrate_kbps / 1000).toFixed(1)} Mb/s`} />
                <Figure label="Lost" value={`${stats.packet_loss_pct}%`} />
                <Figure label="Network trip" value={stats.rtt_ms == null ? '…' : `${Math.round(stats.rtt_ms)} ms`} />
                <Figure label="Path" value={stats.path === 'relay' ? 'Relay' : stats.path === 'direct' ? 'Direct' : '…'} />
              </dl>
            )}
          </div>

          <div className="mt-4 flex flex-wrap items-center gap-2">
            <button type="button" className={TOOL} disabled={!showing} aria-pressed={muted} onClick={() => setMuted((value) => !value)}>{muted ? <VolumeX className="h-4 w-4" /> : <Volume2 className="h-4 w-4" />}{muted ? 'Turn sound on' : 'Mute'}</button>
            <button type="button" className={TOOL} disabled={!showing} onClick={() => { video.current.requestPointerLock?.(); video.current.focus(); }}><MousePointer2 className="h-4 w-4" />Capture mouse</button>
            <button type="button" className={TOOL} disabled={!showing} onClick={fullscreen}><Maximize2 className="h-4 w-4" />Full screen</button>
            <button type="button" className={TOOL} disabled={!showing} aria-pressed={showStats} onClick={() => setShowStats((value) => !value)}><Gauge className="h-4 w-4" />Connection</button>
            {session?.title_id === 'stream-test' && <button type="button" className={TOOL} disabled={!showing || busy} onClick={measureDelay}>{delay == null ? 'Measure delay' : `Delay ${Math.round(delay)} ms`}</button>}
            <button type="button" onClick={stop} disabled={!session || busy || session.state === 'ending'} className="btn-coral ml-auto min-h-11"><Square className="h-4 w-4" />End session</button>
          </div>
          <p className="mt-3 text-sm text-slate-400" role="status">{locked ? 'The mouse is captured. Press Escape to free it.' : 'Click the picture to send keys. Shortcuts that leave the game, such as Alt+Tab, are blocked on the host.'}</p>
          <p className="mt-1 text-sm text-slate-400" role="status">{padText(pad, hostPads)}</p>
        </>
      )}
    </div>
  );
}
