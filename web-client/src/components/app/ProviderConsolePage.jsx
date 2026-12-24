import React, { useEffect, useState } from 'react';
import { ArrowLeft, ClipboardList, KeyRound, LogOut, Server, WalletCards } from 'lucide-react';
import Logo from '../Logo';
import { useProviderSession } from '../../hooks/useProviderSession';
import StatementView from './StatementView';
import {
  fetchEarnings,
  fetchEnrolmentKeys,
  fetchOwnedNodes,
  fetchProviderJobs,
  mintEnrolmentKey,
  revokeEnrolmentKey,
  revokeOwnedNode,
} from '../../services/providerAuthApi';

const PANEL = 'rounded-3xl bg-ink-900 p-5 sm:p-8';
const BUTTON = 'inline-flex min-h-11 items-center justify-center gap-2 rounded-full border border-white/20 px-4 text-sm font-semibold text-slate-100 transition-colors hover:bg-white/10 disabled:opacity-50';
const PRIMARY = 'inline-flex min-h-11 items-center justify-center gap-2 rounded-full bg-coral-500 px-5 text-[15px] font-semibold text-ink-950 transition-colors hover:bg-coral-400 disabled:opacity-50';
const INPUT = 'mt-2 w-full rounded-xl border border-white/15 bg-ink-950 px-4 py-3 text-base text-white focus:border-coral-500 focus:outline-none';
const TABS = [
  { label: 'Machines', icon: Server },
  { label: 'Enrolment keys', icon: KeyRound },
  { label: 'Jobs', icon: ClipboardList },
  { label: 'Earnings', icon: WalletCards },
];

// What an operator has allowed this machine to do, in words.
const approvals = (node) => [
  node.inference_eligible && 'inference', node.render_eligible && 'rendering', node.session_eligible && 'live sessions',
].filter(Boolean);

function formatTime(value) {
  return new Date(value).toLocaleString();
}

function useProviderCollection(fetchItems, token, invalidate) {
  const [revision, setRevision] = useState(0);
  const [result, setResult] = useState({ items: null, error: '' });
  useEffect(() => {
    const controller = new AbortController();
    let timer;
    async function load() {
      try {
        const items = await fetchItems(token, controller.signal);
        if (!controller.signal.aborted) setResult({ items, error: '' });
      } catch (error) {
        if (controller.signal.aborted) return;
        if (error.status === 401) {
          invalidate(token);
          return;
        }
        setResult((previous) => ({ ...previous, error: error.message }));
      }
      if (!controller.signal.aborted) timer = window.setTimeout(load, 15_000);
    }
    load();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [fetchItems, token, invalidate, revision]);
  return { ...result, refresh: () => setRevision((value) => value + 1) };
}

function ProviderSignIn({ mode, authenticate }) {
  const signup = mode === 'signup';
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function submit(event) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    setBusy(true);
    setError('');
    try {
      await authenticate(mode, {
        email: String(fields.get('email') ?? ''),
        password: String(fields.get('password') ?? ''),
        displayName: String(fields.get('displayName') ?? ''),
      });
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className={PANEL + ' mx-auto w-full max-w-md'}>
      <h1 className="display text-2xl">
        {signup ? 'Create a provider account' : 'Sign in to the provider console'}
      </h1>
      <p className="mt-2 text-sm leading-6 text-slate-400">
        Use your provider account to enrol and manage your machines.
      </p>
      <form className="mt-6 grid gap-4" onSubmit={submit}>
        {signup && (
          <label className="block text-sm font-medium">
            Display name
            <input className={INPUT} name="displayName" autoComplete="nickname" maxLength={80} />
          </label>
        )}
        <label className="block text-sm font-medium">
          Email address
          <input className={INPUT} name="email" type="email" autoComplete="username" required maxLength={254} />
        </label>
        <label className="block text-sm font-medium">
          Password
          <input
            className={INPUT}
            name="password"
            type="password"
            autoComplete={signup ? 'new-password' : 'current-password'}
            minLength={signup ? 10 : 1}
            maxLength={256}
            required
          />
        </label>
        {error && <p role="alert" className="text-sm text-red-300">{error}</p>}
        <button className={PRIMARY + ' w-full'} type="submit" disabled={busy}>
          {busy ? 'Please wait…' : signup ? 'Create provider account' : 'Sign in'}
        </button>
      </form>
      <a className="mt-5 inline-block text-sm font-semibold text-white underline underline-offset-4" href={signup ? '#/provider/login' : '#/provider/signup'}>
        {signup ? 'Sign in to an existing provider account' : 'Create a provider account'}
      </a>
    </section>
  );
}

function RevokeControl({ label, onConfirm, disabled }) {
  const [confirming, setConfirming] = useState(false);

  if (confirming) {
    return (
      <div className="flex flex-wrap gap-2" role="group" aria-label={label}>
        <button className={BUTTON + ' border-red-300/35 text-red-200'} type="button" disabled={disabled} onClick={() => {
          setConfirming(false);
          onConfirm();
        }}>Confirm revoke</button>
        <button className={BUTTON} type="button" disabled={disabled} onClick={() => setConfirming(false)}>Cancel</button>
      </div>
    );
  }
  return (
    <button className={BUTTON} type="button" aria-label={label} disabled={disabled} onClick={() => setConfirming(true)}>
      Revoke
    </button>
  );
}

const BADGE = 'inline-flex items-center gap-2 rounded-full px-3 py-1 text-[13px] font-semibold';
const TONE = {
  Approved: 'bg-emerald-300 text-ink-950',
  'Awaiting approval': 'bg-amber-200 text-ink-950',
  Revoked: 'bg-ink-800 text-slate-300',
};

/** One live reading. Without a maximum there is nothing honest to fill a bar
 *  against, so the bar is only drawn for percentages. */
function Reading({ label, value, unit, percent }) {
  if (value == null) return null;
  return (
    <div className="min-w-0">
      <dt className="text-[13px] text-slate-400">{label}</dt>
      <dd className="mt-0.5 font-display text-lg font-semibold tabular-nums">{value}<span className="ml-1 font-sans text-sm font-medium text-slate-400">{unit}</span></dd>
      {percent != null && <div className="mt-2 h-2 rounded-full bg-ink-950"><div className="h-full rounded-full bg-coral-500" style={{ width: `${Math.min(100, Math.max(0, percent))}%` }} /></div>}
    </div>
  );
}

function MachinesPanel({ token, invalidate, onEnrol }) {
  const nodes = useProviderCollection(fetchOwnedNodes, token, invalidate);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState(null);

  async function revoke(nodeId) {
    setBusy(true);
    setMessage(null);
    try {
      await revokeOwnedNode(token, nodeId);
      setMessage({ text: 'Machine credential revoked.' });
      nodes.refresh();
    } catch (error) {
      if (error.status === 401) invalidate(token);
      else setMessage({ error: true, text: error.message });
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className={PANEL}>
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h2 className="text-2xl font-bold tracking-tight">Your machines</h2>
          <p className="mt-1.5 text-[15px] text-slate-300">Review heartbeat and work approval for machines in this account.</p>
        </div>
        <button className={BUTTON} type="button" onClick={nodes.refresh}>Refresh</button>
      </div>
      {nodes.error && <p className="mt-4 text-sm text-red-300" role="alert">{nodes.error}</p>}
      {message && <p className={`mt-4 text-sm ${message.error ? 'text-red-300' : 'text-emerald-300'}`} role={message.error ? 'alert' : 'status'}>{message.text}</p>}
      {!nodes.items && !nodes.error && <p className="mt-6 text-sm text-slate-400" role="status">Loading machines…</p>}
      {nodes.items?.length === 0 && (
        <div className="mt-5 rounded-2xl bg-ink-850 p-6">
          <p className="text-base text-slate-200">This account has no enrolled machines.</p>
          <button className={PRIMARY + ' mt-3'} type="button" onClick={onEnrol}>Set up a machine</button>
        </div>
      )}
      {!!nodes.items?.length && (
        <ul className="mt-5 grid gap-3">
          {nodes.items.map((node) => {
            const name = node.hostname || node.node_id;
            const approved = approvals(node);
            const state = node.revoked_at ? 'Revoked' : approved.length ? 'Approved' : 'Awaiting approval';
            const heartbeat = node.liveness === 'online' ? 'Online' : node.liveness === 'offline' ? 'Offline' : 'No heartbeat yet';
            return (
              <li key={node.node_id} className="rounded-2xl bg-ink-850 p-5 sm:p-6">
                <div className="flex flex-wrap items-start justify-between gap-4">
                <div className="min-w-0 flex-1 basis-40">
                  <h3 className="wrap-anywhere text-lg font-bold">{name}</h3>
                  {node.hostname && <p className="mt-0.5 wrap-anywhere font-mono text-[13px] text-slate-400">{node.node_id}</p>}
                  <p className="mt-3 flex flex-wrap gap-2">
                    <span className={`${BADGE} ${TONE[state]}`}>{state}</span>
                    {!node.revoked_at && <span className={`${BADGE} bg-ink-950 text-slate-200`}><span className={`h-2 w-2 rounded-full ${node.liveness === 'online' ? 'bg-emerald-400' : 'bg-slate-500'}`} />{heartbeat}</span>}
                    {!node.revoked_at && approved.length > 0 && node.liveness === 'online' && (
                      <span className={`${BADGE} bg-ink-950 text-slate-200`}>{node.accepts_work ? 'Accepting work' : 'Work paused'}</span>
                    )}
                  </p>
                </div>
                {!node.revoked_at && (
                  <RevokeControl label={`Revoke machine ${name}`} disabled={busy} onConfirm={() => revoke(node.node_id)} />
                )}
                </div>
                {node.resting_until && !node.revoked_at && (
                  <p className="mt-4 rounded-2xl bg-ink-950 p-4 text-sm leading-6 text-amber-200">Its last three jobs failed, so it gets no work until {new Date(node.resting_until).toLocaleTimeString([], { timeStyle: 'short' })}. Check the app on that computer.</p>
                )}
                {node.liveness === 'online' && !node.revoked_at && (
                  <>
                    <dl className="mt-5 grid grid-cols-2 gap-5 sm:grid-cols-3">
                      <Reading label="GPU load" value={node.gpu_utilisation_pct} unit="%" percent={node.gpu_utilisation_pct} />
                      <Reading label="Temperature" value={node.temperature_c} unit="°C" />
                      <Reading label="Video memory" value={node.vram_total_mb != null ? (node.vram_total_mb / 1024).toFixed(0) : null} unit="GB" />
                    </dl>
                    <p className="mt-4 wrap-anywhere text-sm text-slate-300">
                      {[
                        node.gpu_name, node.ollama_reachable ? 'Ollama reachable' : 'Ollama unavailable',
                        node.session_encoder ? `Can stream ${node.session_profiles.length} ${node.session_profiles.length === 1 ? 'title' : 'titles'}` : 'Streaming not set up',
                      ].filter(Boolean).join(', ')}
                    </p>
                  </>
                )}
                {(node.last_heartbeat_at || (!node.revoked_at && approved.length > 0)) && (
                  <p className="mt-3 text-[13px] text-slate-400">
                    {[
                      !node.revoked_at && approved.length > 0 && `Approved for ${approved.join(', ')}`,
                      node.last_heartbeat_at && `Last heartbeat ${formatTime(node.last_heartbeat_at)}`,
                    ].filter(Boolean).join('. ')}
                  </p>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

function EnrolmentPanel({ token, invalidate }) {
  const keys = useProviderCollection(fetchEnrolmentKeys, token, invalidate);
  const [issued, setIssued] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [copied, setCopied] = useState(false);

  async function issue() {
    setBusy(true);
    setError('');
    setCopied(false);
    try {
      const created = await mintEnrolmentKey(token);
      setIssued(created);
      keys.refresh();
    } catch (failure) {
      if (failure.status === 401) invalidate(token);
      else setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  async function revoke(keyId) {
    setBusy(true);
    setError('');
    try {
      await revokeEnrolmentKey(token, keyId);
      setIssued((current) => current?.enrolment_key_id === keyId ? null : current);
      keys.refresh();
    } catch (failure) {
      if (failure.status === 401) invalidate(token);
      else setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(issued.key);
      setCopied(true);
    } catch {
      setError('Clipboard is unavailable. Select and copy the key manually.');
    }
  }

  return (
    <section className={PANEL}>
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="max-w-xl">
          <h2 className="text-2xl font-bold tracking-tight">Enrolment keys</h2>
          <p className="mt-1 text-sm leading-6 text-slate-400">Generate a key, then paste it into the Windows provider app. Each key expires after 15 minutes and can be used once.</p>
        </div>
        <button className={PRIMARY} type="button" onClick={issue} disabled={busy || Boolean(issued)}>Generate key</button>
      </div>
      {error && <p className="mt-4 text-sm text-red-300" role="alert">{error}</p>}
      {issued && (
        <div className="mt-5 rounded-2xl bg-cobalt-600 p-5">
          <label htmlFor="issued-enrolment-key" className="block text-sm font-semibold">One-time enrolment key</label>
          <p className="mt-1 text-sm text-white/90">Copy it now. The console only shows the full key once.</p>
          <input className={INPUT + ' font-mono'} id="issued-enrolment-key" value={issued.key} readOnly autoComplete="off" onFocus={(event) => event.currentTarget.select()} />
          <div className="mt-3 flex flex-wrap gap-2">
            <button className={BUTTON} type="button" onClick={copy}>{copied ? 'Copied' : 'Copy key'}</button>
            <button className={BUTTON} type="button" onClick={() => setIssued(null)}>Hide key</button>
          </div>
        </div>
      )}
      <div className="mt-6 flex items-center justify-between gap-3">
        <h3 className="text-sm font-semibold">Key history</h3>
        <button className={BUTTON} type="button" onClick={keys.refresh}>Refresh</button>
      </div>
      {keys.error && <p className="mt-4 text-sm text-red-300" role="alert">{keys.error}</p>}
      {!keys.items && !keys.error && <p className="mt-4 text-sm text-slate-400" role="status">Loading keys…</p>}
      {keys.items?.length === 0 && <p className="mt-4 text-sm text-slate-400">No keys generated yet.</p>}
      {!!keys.items?.length && (
        <ul className="mt-3 grid gap-2">
          {keys.items.map((key) => {
            const status = key.revoked_at ? 'Revoked' : key.redeemed_at ? 'Used' :
              new Date(key.expires_at).getTime() <= Date.now() ? 'Expired' : 'Active';
            return (
              <li key={key.enrolment_key_id} className="flex flex-wrap items-center justify-between gap-3 rounded-2xl bg-ink-850 p-4">
                <div>
                  <span className="font-mono text-sm text-slate-200">{key.key_prefix}…</span>
                  <p className="mt-1 text-[13px] text-slate-400">{status} · Expires {formatTime(key.expires_at)}</p>
                </div>
                {status === 'Active' && (
                  <RevokeControl label={`Revoke key ${key.key_prefix}`} disabled={busy} onConfirm={() => revoke(key.enrolment_key_id)} />
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

const JOB_STATUS = {
  claimed: ['Claimed', 'text-cobalt-300'],
  completed: ['Completed', 'text-emerald-300'],
  failed: ['Failed', 'text-red-300'],
  lease_expired: ['Lease expired', 'text-amber-200'],
  cancelled: ['Cancelled', 'text-slate-300'],
};

function JobsPanel({ token, invalidate }) {
  const jobs = useProviderCollection(fetchProviderJobs, token, invalidate);
  return (
    <section className={PANEL}>
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h2 className="text-2xl font-bold tracking-tight">Recent jobs</h2>
          <p className="mt-1.5 text-[15px] text-slate-300">Up to 50 recent claims by machines on this account.</p>
        </div>
        <button className={BUTTON} type="button" onClick={jobs.refresh}>Refresh</button>
      </div>
      {jobs.error && <p className="mt-4 text-sm text-red-300" role="alert">{jobs.error}</p>}
      {!jobs.items && !jobs.error && <p className="mt-6 text-sm text-slate-400" role="status">Loading jobs…</p>}
      {jobs.items?.length === 0 && (
        <p className="mt-5 rounded-2xl bg-ink-850 p-6 text-base text-slate-200">No work has been claimed yet.</p>
      )}
      {!!jobs.items?.length && (
        <ul className="mt-5 divide-y divide-white/12 rounded-2xl bg-ink-850">
          {jobs.items.map((job) => {
            const [status, tone] = JOB_STATUS[job.status];
            return (
              <li key={`${job.workload}:${job.work_id}`} className="grid gap-3 p-4 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
                <div className="min-w-0">
                  <h3 className="text-base font-semibold">{{ inference: 'Model inference', render_frame: 'Blender frame', session: 'Live session' }[job.workload]}</h3>
                  <p className="mt-1 wrap-anywhere font-mono text-[13px] text-slate-400">{job.work_id}</p>
                  <p className="mt-1 wrap-anywhere text-[13px] text-slate-400">Machine {job.node_id}</p>
                </div>
                <div className="min-w-0 text-[13px] text-slate-400 sm:text-right">
                  <p className={`text-sm font-medium ${tone}`}>{status}</p>
                  <p className="mt-1">Claimed {formatTime(job.claimed_at)}</p>
                  {job.completed_at && <p className="mt-1">Finished {formatTime(job.completed_at)}</p>}
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

function EarningsPanel({ token, invalidate }) {
  const earnings = useProviderCollection(fetchEarnings, token, invalidate);
  return (
    <section>
      {earnings.error && <p className="mb-4 text-sm text-red-300" role="alert">{earnings.error}</p>}
      {!earnings.items && !earnings.error && <p className="text-sm text-slate-400" role="status">Loading earnings…</p>}
      {earnings.items && <StatementView statement={earnings.items} balanceLabel="Earned so far" empty="Nothing yet. Earnings appear when a job or session finishes." />}
      <p className="mt-4 text-sm text-slate-400">There are no payouts yet, so nothing here can be withdrawn.</p>
    </section>
  );
}

function ProviderWorkspace({ session }) {
  const [tab, setTab] = useState('Machines');
  const { provider, token, invalidate } = session;

  return (
    <>
      <div className="mb-4 flex flex-wrap items-start justify-between gap-4 rounded-3xl bg-cobalt-500 p-6 text-white sm:p-9">
        <div className="min-w-0">
          <h1 className="display text-[clamp(1.8rem,3.4vw,2.6rem)]">Provider console</h1>
          <p className="mt-3 wrap-anywhere text-base text-white/90">{provider.display_name || provider.email}</p>
          <p className="mt-1 wrap-anywhere text-sm text-white/80">
            Provider account ID <code className="text-white">{provider.provider_account_id}</code>
          </p>
        </div>
        <button type="button" className={BUTTON + ' border-white/50'} onClick={session.logout}><LogOut className="size-4" /> Sign out</button>
      </div>
      <nav aria-label="Provider console sections" className="mb-4 flex gap-2 overflow-x-auto py-1">
        {TABS.map(({ label, icon: Icon }) => (
          <button key={label} aria-pressed={tab === label} type="button" onClick={() => setTab(label)}
            className={'inline-flex min-h-11 shrink-0 items-center gap-2 rounded-full px-5 text-[15px] font-semibold transition-colors ' + (tab === label ? 'bg-white text-ink-950' : 'bg-ink-900 text-slate-200 hover:bg-ink-800')}>
            <Icon className="size-4" /> {label}
          </button>
        ))}
      </nav>
      {tab === 'Machines' && <MachinesPanel token={token} invalidate={invalidate} onEnrol={() => setTab('Enrolment keys')} />}
      {tab === 'Enrolment keys' && <EnrolmentPanel token={token} invalidate={invalidate} />}
      {tab === 'Jobs' && <JobsPanel token={token} invalidate={invalidate} />}
      {tab === 'Earnings' && <EarningsPanel token={token} invalidate={invalidate} />}
    </>
  );
}

export default function ProviderConsolePage({ route, onNavigate }) {
  const session = useProviderSession();
  const mode = route === '/provider/signup' ? 'signup' : 'login';

  return (
    <div className="min-h-screen bg-ink-950 text-slate-100">
      <header>
        <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-3 px-4 py-4 sm:px-6">
          <a href={import.meta.env.BASE_URL} className="inline-flex items-center gap-3 text-lg font-bold tracking-tight"><Logo className="size-9" /> GPUOrbit</a>
          <a href="#/app" className="inline-flex items-center min-h-11 gap-2 text-[15px] font-medium text-slate-300 hover:text-white"><ArrowLeft className="size-4" /> Customer console</a>
        </div>
      </header>
      <main className="mx-auto max-w-5xl px-4 pb-16 pt-3 sm:px-6">
        {session.status === 'loading' && <p role="status" className="text-sm text-slate-300">Checking provider session…</p>}
        {session.status === 'error' && (
          <section className={PANEL} role="alert">
            <h1 className="text-lg font-semibold">Could not check your provider session</h1>
            <p className="mt-2 text-sm text-slate-300">{session.error}</p>
            <button type="button" className={BUTTON + ' mt-4'} onClick={session.refresh}>Retry</button>
          </section>
        )}
        {session.status === 'anonymous' && (
          <ProviderSignIn key={mode} mode={mode} authenticate={async (nextMode, fields) => {
            await session.authenticate(nextMode, fields);
            onNavigate('/provider');
          }} />
        )}
        {session.status === 'authenticated' && (
          <ProviderWorkspace key={session.provider.provider_account_id} session={{
            ...session,
            logout: () => {
              session.logout();
              onNavigate('/provider/login');
            },
          }} />
        )}
      </main>
    </div>
  );
}
