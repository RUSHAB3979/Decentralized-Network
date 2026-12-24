import React, { useEffect, useRef, useState } from 'react';
import {
  ArrowLeft,
  Clock3,
  Download,
  FileArchive,
  Film,
  FolderOpen,
  LoaderCircle,
  RefreshCw,
  Square,
  TriangleAlert,
} from 'lucide-react';
import {
  cancelRenderJob,
  createVideoFromFrames,
  getRenderArtifacts,
  getRenderJob,
  isTerminalRenderStatus,
  RENDER_POLL_INTERVAL_MS,
} from '../../services/renderApi';
import {
  formatBytes,
  formatRenderDate,
  frameErrorText,
  frameProgressText,
  gpuText,
  isVideo,
  outputText,
  workloadText,
  RenderStatusBadge,
  renderStatusLabel,
  renderStatusMessage,
} from './renderJobUi';

const frameStatusStyle = (status) => ({
  completed: 'text-emerald-300',
  running: 'text-violet-300',
  failed: 'text-red-300',
  queued: 'text-cyan-300',
  cancelled: 'text-slate-400',
}[status] ?? 'text-amber-300');

const renderSeconds = (value) => {
  const seconds = Number(value);
  return Number.isFinite(seconds) ? `${seconds.toFixed(1)}s` : '—';
};

function MakeVideo({ jobId, onNavigate }) {
  const [fps, setFps] = useState('24');
  const [limit, setLimit] = useState('1.00');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const make = async (event) => {
    event.preventDefault();
    setBusy(true);
    setError('');
    try {
      const made = await createVideoFromFrames(jobId, { fps: Number(fps), spending_limit_usd: Number(limit) });
      onNavigate(`/app/render/jobs/${made.job_id}`);
    } catch (requestError) {
      setError(requestError.message);
      setBusy(false);
    }
  };

  return (
    <form onSubmit={make} className="rounded-xl border border-white/12 bg-ink-900 p-5">
      <Film className="h-5 w-5 text-violet-300" />
      <h2 className="mt-4 text-sm font-medium text-slate-200">Make a video</h2>
      <p className="mt-2 text-sm leading-5 text-slate-400">Joins these frames into one MP4 without sound, up to 4K.</p>
      <label className="app-field mt-4"><span>Speed</span><select value={fps} onChange={(event) => setFps(event.target.value)}>{['24', '25', '30', '60'].map((value) => <option key={value} value={value}>{value} frames per second</option>)}</select></label>
      <label className="app-field mt-4"><span>Spending limit, in dollars</span><input type="number" min="0.01" step="0.01" required value={limit} onChange={(event) => setLimit(event.target.value)} /></label>
      <button type="submit" disabled={busy} className="mt-4 inline-flex w-full items-center justify-center gap-2 rounded-lg bg-coral-500 px-4 py-2.5 text-sm font-semibold text-ink-950 hover:bg-coral-400 disabled:opacity-40">{busy && <LoaderCircle className="h-3.5 w-3.5 animate-spin" />} Make video</button>
      {error && <p role="alert" className="mt-3 text-[13px] leading-5 text-red-200">{error}</p>}
    </form>
  );
}

export default function RenderJobDetailPage({ jobId, onNavigate }) {
  const [job, setJob] = useState(null);
  const [artifacts, setArtifacts] = useState([]);
  const [artifactExpiry, setArtifactExpiry] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [artifactError, setArtifactError] = useState('');
  const [cancelling, setCancelling] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  const timerRef = useRef(null);

  useEffect(() => {
    let mounted = true;

    const poll = async () => {
      try {
        const nextJob = await getRenderJob(jobId);
        if (!mounted) return;
        setJob(nextJob);
        setError('');
        setLoading(false);

        try {
          const artifactResult = await getRenderArtifacts(jobId);
          if (!mounted) return;
          setArtifacts(artifactResult.artifacts ?? []);
          setArtifactExpiry(artifactResult.expires_at ?? null);
          setArtifactError('');
        } catch (requestError) {
          if (!mounted) return;
          setArtifactError(requestError.message);
        }

        if (!isTerminalRenderStatus(nextJob.status)) {
          timerRef.current = window.setTimeout(poll, RENDER_POLL_INTERVAL_MS);
        }
      } catch (requestError) {
        if (!mounted) return;
        setError(requestError.message);
        setLoading(false);
        timerRef.current = window.setTimeout(poll, RENDER_POLL_INTERVAL_MS);
      }
    };

    poll();
    return () => {
      mounted = false;
      if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    };
  }, [jobId, refreshKey]);

  const cancel = async () => {
    const confirmed = window.confirm(
      'Cancel this render job? Frames already rendering will finish, and completed or in-flight work may still be billable.',
    );
    if (!confirmed) return;

    if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    setCancelling(true);
    setError('');
    try {
      const cancelledJob = await cancelRenderJob(jobId);
      setJob(cancelledJob);
      setRefreshKey((value) => value + 1);
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setCancelling(false);
    }
  };

  const artifactsByFrame = new Map(artifacts.map((artifact) => [artifact.frame_number, artifact]));
  const terminal = job ? isTerminalRenderStatus(job.status) : false;

  if (loading) {
    return (
      <div className="mx-auto flex min-h-[calc(100vh-72px)] max-w-5xl flex-col items-center justify-center px-6 text-center">
        <LoaderCircle className="h-7 w-7 animate-spin text-cyan-300" />
        <p className="mt-4 text-sm text-slate-400">Loading render job…</p>
      </div>
    );
  }

  if (!job) {
    return (
      <div className="mx-auto max-w-3xl px-4 py-10 sm:px-7">
        <button type="button" onClick={() => onNavigate('/app/render/jobs')} className="flex items-center gap-2 text-sm text-slate-400 hover:text-white"><ArrowLeft className="h-3.5 w-3.5" /> Render jobs</button>
        <div className="mt-8 rounded-xl border border-red-300/20 bg-red-300/[0.04] p-6 text-red-200"><TriangleAlert className="h-5 w-5 text-red-300" /><h1 className="mt-4 text-lg font-medium">Render job unavailable</h1><p className="mt-2 text-sm leading-6">{error}</p><button type="button" onClick={() => setRefreshKey((value) => value + 1)} className="mt-5 inline-flex items-center gap-2 rounded-lg border border-red-200/20 px-4 py-2.5 text-sm"><RefreshCw className="h-3.5 w-3.5" /> Retry</button></div>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-[1180px] px-4 py-7 sm:px-7 lg:px-9 lg:py-10">
      <button type="button" onClick={() => onNavigate('/app/render/jobs')} className="flex items-center gap-2 text-sm font-medium text-slate-400 hover:text-white"><ArrowLeft className="h-3.5 w-3.5" /> All render jobs</button>

      <section className="mt-6 rounded-2xl border border-white/12 bg-ink-900 p-6 sm:p-8">
        <div className="flex flex-wrap items-start justify-between gap-5">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-3"><RenderStatusBadge status={job.status} />{!terminal && <span className="text-[13px] font-medium text-slate-400">Refreshing every {RENDER_POLL_INTERVAL_MS / 1000}s</span>}</div>
            {job.source_name && <p className="mt-4 break-words text-lg font-semibold text-slate-100">{job.source_name}</p>}
            <h1 className={job.source_name ? 'mt-1 break-all font-mono text-sm text-slate-400' : 'mt-4 break-all font-mono text-lg text-slate-100 sm:text-2xl'}>{job.job_id}</h1>
            <p className="mt-3 text-sm leading-6 text-slate-400">{renderStatusMessage(job)}</p>
          </div>
          <div className="flex flex-wrap gap-3">
            {job.project_id && <button type="button" onClick={() => onNavigate(`/app/projects/${job.project_id}`)} className="inline-flex items-center gap-2 rounded-lg border border-white/12 px-4 py-2.5 text-sm text-slate-300 hover:text-white"><FolderOpen className="h-3.5 w-3.5" /> Open project</button>}
            <button type="button" onClick={() => setRefreshKey((value) => value + 1)} className="inline-flex items-center gap-2 rounded-lg border border-white/12 px-4 py-2.5 text-sm text-slate-400 hover:text-white"><RefreshCw className="h-3.5 w-3.5" /> Refresh</button>
            {!terminal && <button type="button" disabled={cancelling} onClick={cancel} className="inline-flex items-center gap-2 rounded-lg border border-red-300/20 bg-red-300/[0.04] px-4 py-2.5 text-sm text-red-200 hover:text-red-100 disabled:opacity-50">{cancelling ? <LoaderCircle className="h-3.5 w-3.5 animate-spin" /> : <Square className="h-3.5 w-3.5" />}{cancelling ? 'Cancelling…' : 'Cancel job'}</button>}
          </div>
        </div>

        {error && <div className="mt-5 flex items-start gap-3 rounded-lg border border-red-300/20 bg-red-300/[0.04] p-4 text-sm leading-5 text-red-200"><TriangleAlert className="mt-0.5 h-4 w-4 shrink-0 text-red-300" />{error}</div>}

        <div className="mt-7 grid gap-px overflow-hidden rounded-xl border border-white/12 bg-white/[0.06] sm:grid-cols-2 lg:grid-cols-4">
          {[
            ['Progress', frameProgressText(job)],
            ['Configuration', workloadText(job)],
            ['Output', outputText(job)],
            ['Submitted', formatRenderDate(job.created_at)],
          ].map(([label, value]) => <div key={label} className="bg-ink-950 p-5"><p className="text-[13px] font-medium text-slate-400">{label}</p><p className="mt-2 text-sm leading-5 text-slate-300">{value}</p></div>)}
        </div>
      </section>

      <div className="mt-5 grid gap-5 lg:grid-cols-[minmax(0,1fr)_300px]">
        <section className="overflow-hidden rounded-xl border border-white/12 bg-ink-900">
          <div className="border-b border-white/12 p-5 sm:flex sm:items-end sm:justify-between sm:gap-4">
            <div><h2 className="text-sm font-medium text-slate-200">{isVideo(job) ? 'Video' : 'Frames'}</h2><p className="mt-1 text-sm text-slate-400">{isVideo(job) ? 'One machine makes the whole file.' : 'Each row is independently claimed, rendered, and retried.'}</p></div>
            <p className="mt-3 font-mono text-[13px] text-slate-400 sm:mt-0">{!isVideo(job) && `${job.frames?.length ?? 0} frame records`}</p>
          </div>

          {job.frames?.length ? (
            <div className="divide-y divide-white/12">
              {job.frames.map((frame) => {
                const artifact = artifactsByFrame.get(frame.frame_number);
                return (
                  <article key={frame.frame_number} className="grid gap-4 p-5 sm:grid-cols-[90px_minmax(0,1fr)_auto] sm:items-center">
                    <div><p className="text-[13px] font-medium text-slate-400">{isVideo(job) ? 'File' : 'Frame'}</p><p className="mt-1 font-mono text-base text-slate-200">{frame.frame_number}</p></div>
                    <div>
                      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
                        <span className={`text-[13px] font-medium ${frameStatusStyle(frame.status)}`}>{renderStatusLabel(frame.status)}</span>
                        <span className="text-[13px] text-slate-400">Attempts: {frame.attempts}</span>
                        <span className="text-[13px] text-slate-400">Render time: {renderSeconds(frame.render_seconds)}</span>
                      </div>
                      {frame.error_code && <p className="mt-2 font-mono text-[13px] text-red-200">{frameErrorText(frame.error_code)}</p>}
                      {frame.completed_at && <p className="mt-2 text-[13px] text-slate-400">Completed {formatRenderDate(frame.completed_at)}</p>}
                    </div>
                    {artifact ? <a href={artifact.url} target="_blank" rel="noreferrer" download className="inline-flex items-center justify-center gap-2 rounded-lg border border-cyan-300/15 bg-cyan-300/[0.03] px-3 py-2.5 text-[13px] text-cyan-200 hover:bg-cyan-300/[0.06]"><Download className="h-3.5 w-3.5" /> Download · {formatBytes(artifact.bytes)}</a> : <span className="text-[13px] font-medium text-slate-500">No artifact yet</span>}
                  </article>
                );
              })}
            </div>
          ) : (
            <div className="flex min-h-52 flex-col items-center justify-center p-8 text-center"><Clock3 className="h-6 w-6 text-slate-500" /><p className="mt-4 text-sm text-slate-400">{job.status === 'awaiting_upload' ? 'Frames are created only after the upload is confirmed.' : 'No frame records are available yet.'}</p></div>
          )}
        </section>

        <aside className="space-y-4">
          {job.status === 'completed' && job.output_format === 'png' && <MakeVideo jobId={job.job_id} onNavigate={onNavigate} />}
          {job.frames_job_id && <button type="button" onClick={() => onNavigate(`/app/render/jobs/${job.frames_job_id}`)} className="w-full rounded-xl border border-white/12 bg-ink-900 p-5 text-left text-sm font-medium text-cyan-200 hover:text-white">See the render these frames came from</button>}
          <section className="rounded-xl border border-white/12 bg-ink-900 p-5">
            <FileArchive className="h-5 w-5 text-cyan-300" />
            <h2 className="mt-4 text-sm font-medium text-slate-200">Job details</h2>
            <dl className="mt-4 space-y-3 text-sm">
              <div className="flex justify-between gap-4"><dt className="text-slate-400">Source size</dt><dd className="font-mono text-slate-300">{formatBytes(job.source_bytes)}</dd></div>
              <div className="flex justify-between gap-4"><dt className="text-slate-400">Spending limit</dt><dd className="font-mono text-slate-300">${Number(job.spending_limit_usd).toFixed(2)}</dd></div>
              {!isVideo(job) && <div className="flex justify-between gap-4"><dt className="text-slate-400">GPU size</dt><dd className="text-right text-slate-300">{gpuText(job.min_vram_mb)}</dd></div>}
              <div className="flex justify-between gap-4"><dt className="text-slate-400">Uploaded</dt><dd className="text-right text-slate-300">{formatRenderDate(job.uploaded_at)}</dd></div>
            </dl>
          </section>

          <section className="rounded-xl border border-white/12 bg-ink-900 p-5">
            <Download className="h-5 w-5 text-emerald-300" />
            <h2 className="mt-4 text-sm font-medium text-slate-200">Artifacts</h2>
            <p className="mt-2 text-sm leading-5 text-slate-400">{artifacts.length ? `${artifacts.length} completed frame ${artifacts.length === 1 ? 'artifact' : 'artifacts'} available.` : 'Downloads appear beside completed frames.'}</p>
            {artifactExpiry && <p className="mt-3 text-[13px] leading-4 text-slate-400">Current signed links expire {formatRenderDate(artifactExpiry)}. Refresh to request new links.</p>}
            {artifactError && <p className="mt-3 rounded-lg border border-amber-300/15 bg-amber-300/[0.04] p-3 text-[13px] leading-5 text-amber-200">Artifact links could not be refreshed: {artifactError}</p>}
          </section>
        </aside>
      </div>
    </div>
  );
}
