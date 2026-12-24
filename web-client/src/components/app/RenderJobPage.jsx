import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowLeft,
  CheckCircle2,
  ChevronRight,
  Clapperboard,
  Cpu,
  FileArchive,
  Film,
  HardDriveUpload,
  Info,
  List,
  LoaderCircle,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  TriangleAlert,
} from 'lucide-react';
import {
  confirmRenderUpload,
  createMediaJob,
  createRenderJob,
  reissueRenderUploadUrl,
  uploadRenderSource,
} from '../../services/renderApi';
import { convertProjectFile, getProjectFile, renderProjectFile } from '../../services/projectApi';
import GpuSizePicker from './GpuSizePicker';
import RenderQuote from './RenderQuote';
import {
  formatBytes,
  outputText,
  VIDEO_PRESETS,
  workloadText,
  RenderStatusBadge,
  renderStatusMessage,
} from './renderJobUi';

const INITIAL_SUBMISSION = {
  phase: 'idle',
  failedStep: null,
  error: '',
  job: null,
  upload: { loaded: 0, total: 0, percent: 0 },
};

const SubmissionState = ({ submission, file, onNavigate, onReset, onRetryConfirmation, onRetryUpload }) => {
  const { phase, failedStep, error, job, upload } = submission;
  const uploading = phase === 'uploading';
  const confirming = phase === 'confirming';
  const complete = phase === 'complete';
  const failed = phase === 'error';
  const uploadFailed = failed && failedStep === 'upload';
  const confirmationFailed = failed && failedStep === 'confirmation';

  const title = uploadFailed
    ? 'The project upload did not complete.'
    : confirmationFailed
      ? 'The upload confirmation needs attention.'
      : complete
        ? 'Your job is in the queue.'
        : uploading
          ? 'Uploading your project directly to storage.'
          : 'Confirming the uploaded project.';

  return (
    <div className="mx-auto max-w-4xl px-4 py-10 sm:px-7 lg:py-16">
      <div className={`relative overflow-hidden rounded-2xl border bg-ink-900 p-7 sm:p-10 ${failed ? 'border-amber-300/20' : 'border-emerald-300/15'}`}>
        <div className="pointer-events-none absolute right-0 top-0 h-72 w-72 rounded-full bg-emerald-400/[0.08] blur-[100px]" />
        <div className="relative">
          <span className={`flex h-12 w-12 items-center justify-center rounded-xl border ${failed ? 'border-amber-300/20 bg-amber-300/[0.06] text-amber-300' : 'border-emerald-300/20 bg-emerald-300/[0.06] text-emerald-300'}`}>
            {failed ? <TriangleAlert className="h-6 w-6" /> : complete ? <CheckCircle2 className="h-6 w-6" /> : <LoaderCircle className="h-6 w-6 animate-spin" />}
          </span>
          <div className="mt-6 flex flex-wrap items-center gap-3">
            <p className="text-[13px] font-medium text-emerald-300">Live render job</p>
            <RenderStatusBadge status={job.status} />
          </div>
          <h1 className="mt-3 display text-2xl  text-slate-100 sm:text-[2.1rem]">{title}</h1>

          {failed ? (
            <p className="mt-4 max-w-2xl rounded-lg border border-amber-300/15 bg-amber-300/[0.04] p-4 text-sm leading-6 text-amber-200">{error}</p>
          ) : (
            <p className="mt-4 max-w-2xl text-sm leading-7 text-slate-400">
              {complete ? renderStatusMessage(job) : uploading ? 'Keep this tab open until the file reaches 100%.' : 'The orchestrator is verifying the object and creating one work item per frame.'}
            </p>
          )}

          {(uploading || confirming || uploadFailed) && (
            <div className="mt-7 rounded-xl border border-white/12 bg-ink-950 p-5">
              <div className="flex items-center justify-between gap-4 text-sm">
                <span className="text-slate-400">Project upload</span>
                <span className="font-mono text-slate-200">{upload.percent}%</span>
              </div>
              <div className="mt-3 h-2 overflow-hidden rounded-full bg-white/[0.06]" role="progressbar" aria-label="Project upload progress" aria-valuemin="0" aria-valuemax="100" aria-valuenow={upload.percent}>
                <div className={`h-full rounded-full ${uploadFailed ? 'bg-amber-300' : 'bg-cyan-300'}`} style={{ width: `${upload.percent}%` }} />
              </div>
              <p className="mt-2 text-right font-mono text-[13px] text-slate-400">{formatBytes(upload.loaded)} of {formatBytes(upload.total || file?.size)}</p>
            </div>
          )}

          <dl className="mt-8 grid gap-3 rounded-xl border border-white/12 bg-ink-950 p-5 sm:grid-cols-2">
            <div><dt className="text-[13px] font-medium text-slate-400">Project</dt><dd className="mt-1.5 truncate text-sm text-slate-200">{file?.name}</dd></div>
            <div><dt className="text-[13px] font-medium text-slate-400">Job ID</dt><dd className="mt-1.5 break-all font-mono text-sm text-cyan-200">{job.job_id}</dd></div>
            <div><dt className="text-[13px] font-medium text-slate-400">Workload</dt><dd className="mt-1.5 text-sm text-slate-200">{workloadText(job)}</dd></div>
            <div><dt className="text-[13px] font-medium text-slate-400">Output</dt><dd className="mt-1.5 text-sm text-slate-200">{outputText(job)}</dd></div>
          </dl>

          {uploadFailed && (
            <p className="mt-4 text-sm leading-5 text-slate-400">This job is still <span className="font-mono text-amber-300">awaiting_upload</span>. It has not been fanned out to renderers.</p>
          )}

          <div className="mt-8 flex flex-wrap gap-3">
            {(complete || failed) && <button type="button" onClick={() => onNavigate(`/app/render/jobs/${job.job_id}`)} className="inline-flex items-center gap-2 rounded-lg bg-coral-500 hover:bg-coral-400 px-5 py-3 text-sm font-semibold text-ink-950">View job details <ChevronRight className="h-3.5 w-3.5" /></button>}
            {uploadFailed && file && <button type="button" onClick={onRetryUpload} className="inline-flex items-center gap-2 rounded-lg bg-coral-500 hover:bg-coral-400 px-5 py-3 text-sm font-semibold text-ink-950"><RotateCcw className="h-3.5 w-3.5" /> Retry upload</button>}
            {confirmationFailed && <button type="button" onClick={onRetryConfirmation} className="inline-flex items-center gap-2 rounded-lg bg-coral-500 hover:bg-coral-400 px-5 py-3 text-sm font-semibold text-ink-950"><RotateCcw className="h-3.5 w-3.5" /> Retry confirmation</button>}
            {(complete || failed) && <button type="button" onClick={onReset} className="inline-flex items-center gap-2 rounded-lg border border-white/12 bg-ink-900 px-5 py-3 text-sm font-semibold text-slate-300 hover:text-white"><RotateCcw className="h-3.5 w-3.5" /> Create another job</button>}
            <button type="button" onClick={() => onNavigate('/app/render/jobs')} className="inline-flex items-center gap-2 rounded-lg border border-white/12 bg-ink-900 px-5 py-3 text-sm font-semibold text-slate-300 hover:text-white"><List className="h-3.5 w-3.5" /> All render jobs</button>
          </div>
        </div>
      </div>
    </div>
  );
};

// With `fileId` the job is made from a file already in a project, so there is
// nothing to upload and the job starts as soon as it is submitted.
const RenderJobPage = ({ fileId, onNavigate }) => {
  const [kind, setKind] = useState('blender');
  const [preset, setPreset] = useState('mp4-1080p');
  const [file, setFile] = useState(null);
  const [engine, setEngine] = useState('cycles');
  const [version, setVersion] = useState('4.3');
  const [minVram, setMinVram] = useState(8_000);
  const [region, setRegion] = useState('auto');
  const [frameStart, setFrameStart] = useState(1);
  const [frameEnd, setFrameEnd] = useState(120);
  const [output, setOutput] = useState('png');
  const [spendingLimit, setSpendingLimit] = useState('5.00');
  const [submission, setSubmission] = useState(INITIAL_SUBMISSION);
  const uploadController = useRef(null);

  const [stored, setStored] = useState(null);
  const [storedError, setStoredError] = useState('');
  const lastRequest = useRef({ body: '', id: '' });

  useEffect(() => () => uploadController.current?.abort(), []);
  useEffect(() => {
    if (!fileId) return undefined;
    let mounted = true;
    getProjectFile(fileId).then((found) => {
      if (!mounted) return;
      setStored(found);
      setKind(found.kind === 'video' ? 'video' : 'blender');
    }).catch((requestError) => { if (mounted) setStoredError(requestError.message); });
    return () => { mounted = false; };
  }, [fileId]);

  const submitStored = async (options) => {
    // The same settings keep the same id. If the reply was lost, pressing the
    // button again finds the job that already started.
    const body = JSON.stringify(options);
    if (lastRequest.current.body !== body) lastRequest.current = { body, id: crypto.randomUUID() };
    setSubmission({ ...INITIAL_SUBMISSION, phase: 'creating' });
    try {
      const start = stored.kind === 'video' ? convertProjectFile : renderProjectFile;
      const job = await start(fileId, { ...options, request_id: lastRequest.current.id });
      onNavigate(`/app/render/jobs/${job.job_id}`);
    } catch (requestError) {
      setSubmission({ ...INITIAL_SUBMISSION, phase: 'error', failedStep: 'create', error: requestError.message });
    }
  };

  const frameCount = useMemo(() => {
    const start = Number(frameStart) || 1;
    const end = Number(frameEnd) || start;
    return Math.max(1, end - start + 1);
  }, [frameStart, frameEnd]);
  const [quoted, setQuoted] = useState(null);
  const quote = quoted?.frame_count === frameCount ? quoted : null;
  const takeQuote = (next) => {
    setQuoted(next);
    if (next) setSpendingLimit((next.max_micros / 1_000_000).toFixed(2));
  };

  const submit = async (event) => {
    event.preventDefault();
    if (fileId ? !stored : !file) return;

    const start = Number(frameStart);
    const end = Number(frameEnd);
    const limit = Number(spendingLimit);
    const supportedOutput = output === 'png' || output === 'exr';
    const supportedEngine = engine === 'cycles' || engine === 'eevee';
    const video = kind === 'video';
    const badFrames = !Number.isInteger(start) || start < 1 || !Number.isInteger(end) || end < start || !supportedOutput || !supportedEngine;
    if (!Number.isFinite(limit) || limit < 0.01 || (!video && badFrames)) {
      setSubmission({ ...INITIAL_SUBMISSION, phase: 'error', failedStep: 'create', error: 'Check the frame range, render engine, output format, and spending limit, then try again.' });
      return;
    }

    const options = video ? { preset, spending_limit_usd: limit } : {
      blender_version: version,
      engine,
      frame_start: start,
      frame_end: end,
      output_format: output,
      spending_limit_usd: limit,
      min_vram_mb: minVram,
      ...(quote ? { quote_id: quote.quote_id } : {}),
    };
    if (fileId) {
      await submitStored(options);
      return;
    }

    let createdJob = null;
    let uploadFinished = false;
    setSubmission({ ...INITIAL_SUBMISSION, phase: 'creating' });

    try {
      const payload = { ...options, source_bytes: file.size };
      // The 202 response intentionally contains only upload coordination data.
      // Retain the submitted fields locally so the in-progress and failed-upload
      // states can still describe the job before the full view is available.
      createdJob = {
        ...payload,
        ...(video ? { engine: 'ffmpeg' } : {}),
        ...await (video ? createMediaJob(payload) : createRenderJob(payload)),
      };
      setSubmission({
        ...INITIAL_SUBMISSION,
        phase: 'uploading',
        job: createdJob,
        upload: { loaded: 0, total: file.size, percent: 0 },
      });
      window.scrollTo({ top: 0, behavior: 'smooth' });

      uploadController.current = new AbortController();
      await uploadRenderSource(createdJob.upload_url, file, {
        expiresAt: createdJob.upload_expires_at,
        signal: uploadController.current.signal,
        onProgress: (progress) => setSubmission((current) => ({ ...current, upload: progress })),
      });
      uploadFinished = true;
      setSubmission((current) => ({
        ...current,
        phase: 'confirming',
        upload: { loaded: file.size, total: file.size, percent: 100 },
      }));

      const confirmedJob = await confirmRenderUpload(createdJob.job_id);
      setSubmission((current) => ({ ...current, phase: 'complete', job: confirmedJob }));
    } catch (requestError) {
      setSubmission((current) => ({
        ...current,
        phase: 'error',
        failedStep: createdJob ? (uploadFinished ? 'confirmation' : 'upload') : 'create',
        error: requestError.message,
        job: createdJob ?? current.job,
      }));
    } finally {
      uploadController.current = null;
    }
  };

  // The job survives a failed upload; only the signature expired. Asking for a
  // fresh one keeps the same job_id, frame range and object key, so a slow
  // connection costs a retry rather than a second orphaned job row.
  const retryUpload = async () => {
    const job = submission.job;
    if (!job || !file) return;
    let uploadFinished = false;
    setSubmission((current) => ({
      ...current,
      phase: 'uploading',
      error: '',
      failedStep: null,
      upload: { loaded: 0, total: file.size, percent: 0 },
    }));
    try {
      const refreshed = await reissueRenderUploadUrl(job.job_id);
      uploadController.current = new AbortController();
      await uploadRenderSource(refreshed.upload_url, file, {
        expiresAt: refreshed.upload_expires_at,
        signal: uploadController.current.signal,
        onProgress: (progress) => setSubmission((current) => ({ ...current, upload: progress })),
      });
      uploadFinished = true;
      setSubmission((current) => ({
        ...current,
        phase: 'confirming',
        upload: { loaded: file.size, total: file.size, percent: 100 },
      }));
      const confirmedJob = await confirmRenderUpload(job.job_id);
      setSubmission((current) => ({ ...current, phase: 'complete', job: confirmedJob }));
    } catch (requestError) {
      setSubmission((current) => ({
        ...current,
        phase: 'error',
        failedStep: uploadFinished ? 'confirmation' : 'upload',
        error: requestError.message,
      }));
    } finally {
      uploadController.current = null;
    }
  };

  const retryConfirmation = async () => {
    if (!submission.job) return;
    setSubmission((current) => ({ ...current, phase: 'confirming', error: '', failedStep: null }));
    try {
      const confirmedJob = await confirmRenderUpload(submission.job.job_id);
      setSubmission((current) => ({ ...current, phase: 'complete', job: confirmedJob }));
    } catch (requestError) {
      setSubmission((current) => ({ ...current, phase: 'error', failedStep: 'confirmation', error: requestError.message }));
    }
  };

  const reset = () => {
    uploadController.current?.abort();
    setSubmission(INITIAL_SUBMISSION);
    setFile(null);
    setQuoted(null); // A quote works for one job.
    setFrameStart(1);
    setFrameEnd(120);
  };

  if (submission.job) {
    return <SubmissionState submission={submission} file={file} onNavigate={onNavigate} onReset={reset} onRetryConfirmation={retryConfirmation} onRetryUpload={retryUpload} />;
  }

  const creating = submission.phase === 'creating';
  const ready = fileId ? stored?.status === 'ready' : Boolean(file);

  if (fileId && !stored) {
    return (
      <div className="mx-auto max-w-[1380px] px-4 py-7 sm:px-7 lg:px-9 lg:py-10">
        <button type="button" onClick={() => onNavigate('/app/projects')} className="flex items-center gap-2 text-sm font-medium text-slate-400 hover:text-white"><ArrowLeft className="h-3.5 w-3.5" /> All projects</button>
        <p role={storedError ? 'alert' : undefined} className="mt-8 text-sm text-slate-300">{storedError || 'Loading file…'}</p>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-[1380px] px-4 py-7 sm:px-7 lg:px-9 lg:py-10">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <button type="button" onClick={() => onNavigate(stored ? `/app/projects/${stored.project_id}` : '/app')} className="flex min-w-0 items-center gap-2 text-left text-sm font-medium text-slate-400 transition-colors hover:text-white">
          <ArrowLeft className="h-3.5 w-3.5 shrink-0" /> <span className="truncate">{stored ? stored.project_name : 'Marketplace overview'}</span>
        </button>
        <button type="button" onClick={() => onNavigate('/app/render/jobs')} className="flex items-center gap-2 text-sm font-medium text-cyan-200 transition-colors hover:text-cyan-200">
          <List className="h-3.5 w-3.5" /> View render jobs
        </button>
      </div>

      <div className="mt-6 flex flex-wrap items-end justify-between gap-5">
        <div>
          <div className="flex items-center gap-2 text-[13px] font-medium text-cyan-300">
            <Clapperboard className="h-3.5 w-3.5" /> Render and video
          </div>
          <h1 className="mt-3 display text-2xl  text-slate-100 sm:text-[2.1rem]">{kind === 'video' ? 'Convert a video' : 'Create a Blender render job'}</h1>
          <p className="mt-3 max-w-2xl text-sm leading-6 text-slate-400">{kind === 'video' ? 'Get an MP4 that plays almost everywhere, or upscale it to double size. Location data is removed.' : 'Each frame is rendered separately, so one failed frame does not restart the rest.'}</p>
        </div>
        <span className="rounded-full border border-emerald-300/15 bg-emerald-300/[0.04] px-3 py-1.5 text-[13px] font-medium text-emerald-300">{fileId ? 'No upload needed' : 'Live API · direct upload'}</span>
      </div>

      {!fileId && <div role="group" aria-label="Kind of job" className="mt-7 inline-flex rounded-full bg-ink-900 p-1">
        {[['blender', 'Blender render'], ['video', 'Convert a video']].map(([id, label]) => (
          <button key={id} type="button" aria-pressed={kind === id} disabled={creating} onClick={() => { setKind(id); setFile(null); }} className={`rounded-full px-5 py-2.5 text-sm font-semibold transition-colors ${kind === id ? 'bg-white text-ink-950' : 'text-slate-300 hover:text-white'}`}>{label}</button>
        ))}
      </div>}

      <form onSubmit={submit} className="mt-6 grid gap-5 xl:grid-cols-[minmax(0,1fr)_360px]">
        <div className="space-y-5">
          <section className="rounded-xl border border-white/12 bg-ink-900 p-5 sm:p-6">
            <div className="flex items-start gap-3">
              <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-cyan-300/15 bg-cyan-300/[0.04] text-cyan-300"><HardDriveUpload className="h-4 w-4" /></span>
              <div><h2 className="text-sm font-medium text-slate-100">{kind === 'video' ? 'Video file' : 'Project file'}</h2><p className="mt-1 text-sm text-slate-400">{kind === 'video' ? 'MP4, MOV, MKV, WebM, AVI or MXF, up to 2 GB.' : 'Use a packed Blender project with all external assets included.'}</p></div>
            </div>
            {stored ? (
              <div className="mt-5 rounded-xl border border-white/12 bg-ink-950 p-5">
                <p className="break-words text-[15px] font-medium text-slate-200">{stored.name}</p>
                <p className="mt-1 text-sm text-slate-400">{formatBytes(stored.bytes)} · already in storage</p>
                {!ready && <p role="alert" className="mt-3 text-sm text-amber-200">This file did not finish uploading.</p>}
              </div>
            ) : (<>
            <label className="mt-5 flex min-h-44 cursor-pointer flex-col items-center justify-center rounded-xl border border-dashed border-white/[0.12] bg-black/15 px-5 text-center transition-colors hover:border-cyan-300/30 hover:bg-cyan-300/[0.025]">
              <input key={kind} type="file" accept={kind === 'video' ? 'video/*,.mkv,.mxf' : '.blend'} required className="sr-only" onChange={(event) => setFile(event.target.files?.[0] || null)} />
              <FileArchive className="h-7 w-7 text-slate-400" />
              <p className="mt-3 text-sm font-medium text-slate-300">{file ? file.name : kind === 'video' ? 'Choose a video' : 'Choose a .blend project'}</p>
              <p className="mt-1 text-sm text-slate-400">{file ? `${formatBytes(file.size)} · ready for direct upload` : 'The selected file uploads directly to signed object storage'}</p>
            </label>
            <p className="mt-3 text-sm leading-6 text-slate-400">Want to render it more than once? <button type="button" onClick={() => onNavigate('/app/projects')} className="font-semibold text-cyan-200 underline underline-offset-4 hover:text-white">Put it in a project</button> and upload it only one time.</p>
            </>)}
          </section>

          <section className="rounded-xl border border-white/12 bg-ink-900 p-5 sm:p-6">
            <div className="flex items-start gap-3">
              <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-violet-300/15 bg-violet-300/[0.04] text-violet-300"><Film className="h-4 w-4" /></span>
              <div><h2 className="text-sm font-medium text-slate-100">{kind === 'video' ? 'Result' : 'Render configuration'}</h2><p className="mt-1 text-sm text-slate-400">{kind === 'video' ? 'Sound is kept and becomes stereo.' : 'The server checks these again.'}</p></div>
            </div>

            {kind === 'video' && (
              <label className="app-field mt-6"><span>Convert to</span><select value={preset} onChange={(event) => setPreset(event.target.value)}>{Object.entries(VIDEO_PRESETS).map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select></label>
            )}
            {kind === 'video' && preset === 'upscale-2x' && (
              <p className="mt-3 text-sm leading-6 text-slate-400">A small neural network redraws the edges at twice the size. It is made for animation and 3D renders up to 1080p, and gains little on camera footage.</p>
            )}
            {kind === 'blender' && <><div className="mt-6 grid gap-5 sm:grid-cols-2">
              <label className="app-field"><span>Blender version</span><select value={version} onChange={(event) => setVersion(event.target.value)}><option value="4.5">Blender 4.5 LTS</option><option value="4.3">Blender 4.3</option><option value="4.2">Blender 4.2 LTS</option><option value="3.6">Blender 3.6 LTS</option></select></label>
              <label className="app-field"><span>Render engine</span><select value={engine} onChange={(event) => setEngine(event.target.value)}><option value="cycles">Cycles</option><option value="eevee">Eevee</option></select></label>
              <label className="app-field"><span>Start frame</span><input type="number" min="1" step="1" value={frameStart} onChange={(event) => setFrameStart(event.target.value)} required /></label>
              <label className="app-field"><span>End frame</span><input type="number" min={frameStart || 1} step="1" value={frameEnd} onChange={(event) => setFrameEnd(event.target.value)} required /></label>
              <label className="app-field"><span>Output format</span><select value={output} onChange={(event) => setOutput(event.target.value)}><option value="png">PNG sequence</option><option value="exr">OpenEXR sequence</option></select></label>
              <label className="app-field"><span>Region preference · Preview</span><select value={region} onChange={(event) => setRegion(event.target.value)}><option value="auto">Auto · best value</option><option value="india">India</option><option value="asia">Asia Pacific</option><option value="global">Global</option></select></label>
            </div>
            <p className="mt-4 text-[13px] leading-5 text-slate-400">Region is a preview preference and is not part of the current render-job API contract. To get a video, choose PNG and join the frames from the job page when they are done.</p></>}
          </section>

          {kind === 'blender' && <section className="rounded-xl border border-white/12 bg-ink-900 p-5 sm:p-6">
            <div className="flex items-start gap-3">
              <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-amber-300/15 bg-amber-300/[0.04] text-amber-300"><Cpu className="h-4 w-4" /></span>
              <div><h2 className="text-sm font-medium text-slate-100">GPU size</h2><p className="mt-1 text-sm text-slate-400">Only machines with this much graphics memory get your frames. A scene that does not fit fails.</p></div>
            </div>
            <GpuSizePicker value={minVram} onChange={setMinVram} blenderVersion={version} disabled={creating} />
          </section>}
        </div>

        <aside className="space-y-5 xl:sticky xl:top-[92px] xl:self-start">
          <section className="rounded-xl border border-white/12 bg-ink-900 p-5">
            <div className="flex items-center justify-between"><h2 className="text-sm font-medium text-slate-100">Cost</h2><Sparkles className="h-4 w-4 text-indigo-300" /></div>
            <div className="mt-5 space-y-3 border-y border-white/12 py-4 text-sm">
              {kind === 'blender' && <div className="flex justify-between gap-4"><span className="text-slate-400">Frames</span><span className="font-mono text-slate-300">{frameCount}</span></div>}
              <div className="flex justify-between gap-4"><span className="text-slate-400">Output</span><span className="uppercase text-slate-300">{kind === 'video' ? 'mp4' : output}</span></div>
              <div className="flex justify-between gap-4"><span className="text-slate-400">You pay for</span><span className="text-right text-slate-300">Working time only</span></div>
            </div>
            <p className="mt-4 text-[13px] leading-5 text-slate-400">Finished work is charged in test credits, never above your limit. Failed work is free.</p>
            {kind === 'blender' && <RenderQuote frameCount={frameCount} quote={quote} onQuote={takeQuote} disabled={creating} />}
            <label className="app-field mt-5"><span>Hard spending limit</span><div className="relative"><span className="absolute left-3 top-1/2 -translate-y-1/2 text-sm text-slate-400">$</span><input type="number" min="0.01" step="0.01" value={spendingLimit} onChange={(event) => setSpendingLimit(event.target.value)} className="!pl-7" required /></div></label>
            <button type="submit" disabled={!ready || creating} className="group mt-5 flex w-full items-center justify-center gap-2 rounded-lg bg-coral-500 hover:bg-coral-400 px-4 py-3 text-sm font-semibold text-ink-950 transition-all hover:bg-white disabled:cursor-not-allowed disabled:opacity-35">
              {creating ? <><LoaderCircle className="h-3.5 w-3.5 animate-spin" /> Creating job…</> : <>{kind === 'video' ? 'Convert video' : 'Submit render job'} <ChevronRight className="h-3.5 w-3.5 transition-transform group-hover:translate-x-0.5" /></>}
            </button>
            {!fileId && !file && <p className="mt-2 text-center text-[13px] text-slate-400">Choose a file to continue.</p>}
            {submission.phase === 'error' && submission.failedStep === 'create' && <p className="mt-3 rounded-lg border border-red-300/20 bg-red-300/[0.04] p-3 text-sm leading-5 text-red-200">{submission.error}</p>}
          </section>

          <section className="rounded-xl border border-white/12 bg-ink-900 p-5">
            <div className="flex gap-3"><ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-emerald-300" /><div><p className="text-sm font-medium text-slate-300">Pilot safety boundary</p><p className="mt-2 text-sm leading-5 text-slate-400">Only explicitly render-eligible nodes can receive these jobs. That rollout gate limits the pilot; it is not a workload sandbox.</p></div></div>
            <div className="mt-4 flex gap-3 border-t border-white/12 pt-4"><Info className="mt-0.5 h-4 w-4 shrink-0 text-slate-400" /><p className="text-[13px] leading-5 text-slate-400">The owner of the machine could see your file while it works on it. Do not upload anything private.</p></div>
          </section>
        </aside>
      </form>
    </div>
  );
};

export default RenderJobPage;
