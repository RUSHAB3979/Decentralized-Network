import React, { useCallback, useEffect, useRef, useState } from 'react';
import { ArrowLeft, Clapperboard, FileArchive, Film, LoaderCircle, Pencil, Trash2, TriangleAlert, Upload } from 'lucide-react';
import {
  addProjectFile,
  confirmProjectFile,
  deleteProject,
  deleteProjectFile,
  getProject,
  newProjectFileUrl,
  renameProject,
} from '../../services/projectApi';
import {
  isTerminalRenderStatus,
  listRenderJobs,
  RENDER_POLL_INTERVAL_MS,
  uploadRenderSource,
} from '../../services/renderApi';
import RenderJobCard from './RenderJobCard';
import { formatBytes, formatMicros, formatRenderDate } from './renderJobUi';

const QUIET = 'inline-flex items-center gap-2 rounded-lg border border-white/15 px-4 py-2.5 text-sm text-slate-300 hover:text-white disabled:cursor-not-allowed disabled:opacity-40';

function UploadState({ upload, onRetry, onCancel }) {
  const failed = Boolean(upload.error);
  return (
    <div className="mt-4 rounded-xl border border-white/12 bg-ink-950 p-4">
      <div className="flex items-center justify-between gap-4 text-sm"><span className="min-w-0 truncate text-slate-200">{upload.file.name}</span><span className="font-mono text-slate-300">{upload.percent}%</span></div>
      <div className="mt-3 h-2 overflow-hidden rounded-full bg-white/[0.08]" role="progressbar" aria-label="Upload progress" aria-valuemin="0" aria-valuemax="100" aria-valuenow={upload.percent}>
        <div className={`h-full rounded-full ${failed ? 'bg-amber-300' : 'bg-cyan-300'}`} style={{ width: `${upload.percent}%` }} />
      </div>
      {failed
        ? <p role="alert" className="mt-3 text-sm leading-5 text-amber-200">{upload.error}</p>
        : <p className="mt-3 text-[13px] text-slate-400">{upload.percent === 100 ? 'Checking the file.' : 'Keep this page open until it reaches 100%.'}</p>}
      <div className="mt-3 flex flex-wrap gap-2">
        {failed && <button type="button" onClick={onRetry} className={QUIET}>Try again</button>}
        {(failed || upload.percent < 100) && <button type="button" onClick={onCancel} className={QUIET}>{failed ? 'Close' : 'Cancel upload'}</button>}
      </div>
    </div>
  );
}

export default function ProjectPage({ projectId, onNavigate }) {
  const [project, setProject] = useState(null);
  const [jobs, setJobs] = useState([]);
  const [loadError, setLoadError] = useState('');
  const [actionError, setActionError] = useState('');
  const [upload, setUpload] = useState(null);
  const [newName, setNewName] = useState(null);
  const [deleting, setDeleting] = useState(null);
  const [refreshKey, setRefreshKey] = useState(0);
  const controller = useRef(null);
  const refresh = useCallback(() => setRefreshKey((value) => value + 1), []);

  useEffect(() => () => controller.current?.abort(), []);
  useEffect(() => {
    let mounted = true;
    let timer = null;
    const load = async () => {
      let again = true;
      try {
        const [nextProject, nextJobs] = await Promise.all([getProject(projectId), listRenderJobs(projectId)]);
        if (!mounted) return;
        setProject(nextProject);
        setJobs(nextJobs.jobs);
        setLoadError('');
        again = nextJobs.jobs.some((job) => !isTerminalRenderStatus(job.status));
      } catch (requestError) {
        if (!mounted) return;
        setLoadError(requestError.message);
        again = requestError.status !== 404;
      }
      if (again) timer = window.setTimeout(load, RENDER_POLL_INTERVAL_MS);
    };
    load();
    return () => { mounted = false; window.clearTimeout(timer); };
  }, [projectId, refreshKey]);

  // `fileId` is set when an upload is tried again: the file already has its
  // place in the project and only needs a new link.
  const send = async (file, fileId) => {
    const abort = new AbortController();
    controller.current = abort;
    setActionError('');
    let current = { file, fileId, percent: 0, error: '' };
    const show = (change) => { current = { ...current, ...change }; setUpload(current); };
    show({});
    try {
      const link = fileId
        ? await newProjectFileUrl(fileId)
        : await addProjectFile(projectId, { name: file.name, size_bytes: file.size, kind: /\.blend$/i.test(file.name) ? 'blend' : 'video' });
      show({ fileId: link.file.file_id });
      await uploadRenderSource(link.upload_url, file, {
        expiresAt: link.upload_expires_at,
        signal: abort.signal,
        onProgress: ({ percent }) => show({ percent }),
      });
      show({ percent: 100 });
      await confirmProjectFile(link.file.file_id);
      setUpload(null);
    } catch (requestError) {
      show({ error: requestError.message });
    } finally {
      refresh();
    }
  };
  const pick = (event) => {
    const file = event.target.files?.[0];
    event.target.value = ''; // So the same file can be chosen again.
    if (file) send(file);
  };
  const stopUpload = () => {
    if (upload.error) setUpload(null);
    else controller.current?.abort();
  };

  const act = async (work) => {
    setActionError('');
    try { await work(); } catch (requestError) { setActionError(requestError.message); }
    refresh();
  };
  const removeFile = (file) => {
    if (file.status !== 'deleting' && !window.confirm(`Delete “${file.name}” from storage? Frames already made from it stay.`)) return;
    act(() => deleteProjectFile(file.file_id));
  };
  const rename = (event) => {
    event.preventDefault();
    act(async () => { await renameProject(projectId, newName); setNewName(null); });
  };
  const remove = async () => {
    if (project.status !== 'deleting' && !window.confirm(`Delete “${project.name}”? Its files, frames and videos are removed from storage and cannot be brought back. What you paid stays on your bill.`)) return;
    setDeleting('Deleting…');
    setActionError('');
    try {
      await deleteProject(projectId, (left) => setDeleting(`Deleting, ${left} left`));
      onNavigate('/app/projects');
    } catch (requestError) {
      setActionError(requestError.message);
      setDeleting(null);
      refresh();
    }
  };

  const back = <button type="button" onClick={() => onNavigate('/app/projects')} className="flex items-center gap-2 text-sm font-medium text-slate-400 hover:text-white"><ArrowLeft className="h-3.5 w-3.5" /> All projects</button>;
  if (!project) {
    return (
      <div className="mx-auto max-w-[1180px] px-4 py-7 sm:px-7 lg:px-9 lg:py-10">
        {back}
        <p role={loadError ? 'alert' : undefined} className="mt-8 text-sm text-slate-300">{loadError || 'Loading project…'}</p>
      </div>
    );
  }

  const halfDeleted = project.status === 'deleting';
  const uploading = Boolean(upload && !upload.error);
  return (
    <div className="mx-auto max-w-[1180px] px-4 py-7 sm:px-7 lg:px-9 lg:py-10">
      {back}
      <div className="mt-6 flex flex-wrap items-start justify-between gap-5">
        {newName === null ? (
          <h1 className="display min-w-0 break-words text-2xl text-slate-100 sm:text-[2.1rem]">{project.name}</h1>
        ) : (
          <form onSubmit={rename} className="flex min-w-0 flex-1 flex-wrap items-end gap-2">
            <label className="app-field min-w-0 flex-1 basis-60"><span>Project name</span><input autoFocus value={newName} onChange={(event) => setNewName(event.target.value)} maxLength={200} required /></label>
            <button type="submit" disabled={!newName.trim()} className={QUIET}>Save</button>
            <button type="button" onClick={() => setNewName(null)} className={QUIET}>Cancel</button>
          </form>
        )}
        <div className="flex flex-wrap gap-2">
          {!halfDeleted && newName === null && <button type="button" onClick={() => setNewName(project.name)} className={QUIET}><Pencil className="h-3.5 w-3.5" /> Rename</button>}
          <button type="button" disabled={Boolean(deleting) || uploading} onClick={remove} className="inline-flex items-center gap-2 rounded-lg border border-red-300/25 px-4 py-2.5 text-sm text-red-200 hover:text-red-100 disabled:cursor-not-allowed disabled:opacity-50">
            {deleting ? <LoaderCircle className="h-3.5 w-3.5 animate-spin" /> : <Trash2 className="h-3.5 w-3.5" />} {deleting ?? (halfDeleted ? 'Finish deleting' : 'Delete project')}
          </button>
        </div>
      </div>

      {(actionError || loadError) && <p role="alert" className="mt-5 flex items-start gap-3 rounded-xl border border-red-300/20 bg-red-300/[0.04] p-4 text-sm leading-5 text-red-200"><TriangleAlert className="mt-0.5 h-4 w-4 shrink-0 text-red-300" />{actionError || loadError}</p>}
      {halfDeleted && !deleting && <p className="mt-5 rounded-xl border border-amber-300/20 bg-amber-300/[0.04] p-4 text-sm leading-6 text-amber-200">This project is being deleted, but some of its files are still in storage. Press “Finish deleting” to remove the rest.</p>}

      <dl className="mt-6 grid gap-3 sm:grid-cols-3">
        {[['Uploaded files', formatBytes(project.stored_bytes)], ['Jobs', project.jobs], ['Spent', formatMicros(project.spent_micros)]].map(([label, value]) => (
          <div key={label} className="rounded-xl border border-white/12 bg-ink-900 p-5"><dt className="text-[13px] font-medium text-slate-400">{label}</dt><dd className="mt-1.5 text-lg font-semibold text-slate-100">{value}</dd></div>
        ))}
      </dl>

      {!halfDeleted && (
        <>
          <section className="mt-8">
            <div className="flex flex-wrap items-center justify-between gap-4">
              <h2 className="text-lg font-semibold text-slate-100">Files</h2>
              <label className={`inline-flex cursor-pointer items-center gap-2 rounded-lg bg-coral-500 px-4 py-2.5 text-sm font-semibold text-ink-950 focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-white hover:bg-coral-400 ${uploading ? 'pointer-events-none opacity-40' : ''}`}>
                <Upload className="h-4 w-4" /> Add a file
                <input type="file" accept=".blend,video/*,.mkv,.mxf" disabled={uploading} onChange={pick} className="sr-only" />
              </label>
            </div>
            <p className="mt-2 text-sm leading-6 text-slate-400">A packed .blend project or a video, up to 2 GB. A file cannot be changed after upload, so add a new version as a new file. The owner of a machine could see a file while working on it.</p>
            {upload && <UploadState upload={upload} onRetry={() => send(upload.file, upload.fileId)} onCancel={stopUpload} />}
            {project.file_list.length > 0 && (
              <ul className="mt-4 divide-y divide-white/10 rounded-xl border border-white/12 bg-ink-900">
                {project.file_list.filter((file) => !(upload && file.file_id === upload.fileId)).map((file) => {
                  const Icon = file.kind === 'blend' ? FileArchive : Film;
                  return (
                    <li key={file.file_id} className="flex flex-wrap items-center gap-4 p-4 sm:px-5">
                      <Icon className="h-5 w-5 shrink-0 text-cyan-300" />
                      <div className="min-w-0 flex-1 basis-48">
                        <p className="break-words text-[15px] font-medium text-slate-200">{file.name}</p>
                        <p className="mt-1 text-[13px] leading-5 text-slate-400">{formatBytes(file.bytes)} · {file.status === 'ready' ? `added ${formatRenderDate(file.created_at)}` : file.status === 'deleting' ? 'deletion not finished, delete it again' : 'upload not finished, delete it and add it again'}</p>
                      </div>
                      <div className="flex flex-wrap gap-2">
                        {file.status === 'ready' && <button type="button" onClick={() => onNavigate(`/app/render/files/${file.file_id}`)} className={`${QUIET} font-semibold`}>{file.kind === 'blend' ? <><Clapperboard className="h-3.5 w-3.5" /> Render</> : <><Film className="h-3.5 w-3.5" /> Convert</>}</button>}
                        <button type="button" aria-label={`Delete ${file.name}`} onClick={() => removeFile(file)} className={QUIET}><Trash2 className="h-3.5 w-3.5" /></button>
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>

          <section className="mt-10">
            <h2 className="text-lg font-semibold text-slate-100">Jobs</h2>
            {jobs.length === 0
              ? <p className="mt-2 text-sm leading-6 text-slate-400">{project.file_list.some((file) => file.status === 'ready') ? 'Nothing has run yet. Start with one frame to see how it looks and how long it takes.' : 'Add a file first, then render it from here.'}</p>
              : <div className="mt-4 space-y-3">{jobs.map((job) => <RenderJobCard key={job.job_id} job={job} onNavigate={onNavigate} />)}</div>}
          </section>
        </>
      )}
    </div>
  );
}
