import React, { useCallback, useEffect, useState } from 'react';
import { ChevronRight, FolderOpen, LoaderCircle, Plus, TriangleAlert } from 'lucide-react';
import { createProject, listProjects } from '../../services/projectApi';
import { formatBytes, formatMicros, formatRenderDate } from './renderJobUi';

const count = (number, word) => `${number} ${word}${number === 1 ? '' : 's'}`;

export default function ProjectsPage({ onNavigate }) {
  const [data, setData] = useState(null);
  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const load = useCallback(() => listProjects().then((next) => {
    setData(next);
    setError('');
  }).catch((requestError) => setError(requestError.message)), []);
  useEffect(() => { load(); }, [load]);

  const create = async (event) => {
    event.preventDefault();
    setBusy(true);
    setError('');
    try {
      const made = await createProject(name);
      onNavigate(`/app/projects/${made.project_id}`);
    } catch (requestError) {
      setError(requestError.message);
      setBusy(false);
    }
  };

  const used = data ? Math.min(100, (data.stored_bytes / Math.max(1, data.quota_bytes)) * 100) : 0;

  return (
    <div className="mx-auto max-w-[1180px] px-4 py-7 sm:px-7 lg:px-9 lg:py-10">
      <div className="flex flex-wrap items-end justify-between gap-6">
        <div>
          <h1 className="display text-2xl text-slate-100 sm:text-[2.1rem]">Projects</h1>
          <p className="mt-3 max-w-2xl text-sm leading-6 text-slate-400">Upload a file once and render it as often as you like. A project keeps its files, jobs and cost together.</p>
        </div>
        {data && (
          <div className="w-full sm:w-64">
            <p className="text-sm text-slate-300">Uploaded files: {formatBytes(data.stored_bytes)} of {formatBytes(data.quota_bytes)}</p>
            <div className="mt-2 h-2 overflow-hidden rounded-full bg-white/[0.08]" role="progressbar" aria-label="Storage used" aria-valuemin="0" aria-valuemax="100" aria-valuenow={Math.round(used)}>
              <div className={`h-full rounded-full ${used > 90 ? 'bg-amber-300' : 'bg-cyan-300'}`} style={{ width: `${used}%` }} />
            </div>
          </div>
        )}
      </div>

      <form onSubmit={create} className="mt-7 flex flex-wrap items-end gap-3 rounded-xl border border-white/12 bg-ink-900 p-5">
        <label className="app-field min-w-0 flex-1 basis-60"><span>New project</span><input value={name} onChange={(event) => setName(event.target.value)} maxLength={200} placeholder="Short film" required /></label>
        <button type="submit" disabled={busy || !name.trim()} className="inline-flex items-center gap-2 rounded-lg bg-coral-500 px-5 py-3 text-sm font-semibold text-ink-950 hover:bg-coral-400 disabled:cursor-not-allowed disabled:opacity-40">
          {busy ? <LoaderCircle className="h-4 w-4 animate-spin" /> : <Plus className="h-4 w-4" />} Create project
        </button>
      </form>

      {error && (
        <div role="alert" className="mt-5 flex flex-wrap items-center gap-3 rounded-xl border border-red-300/20 bg-red-300/[0.04] p-4 text-sm leading-5 text-red-200">
          <TriangleAlert className="h-4 w-4 shrink-0 text-red-300" /><span className="min-w-0 flex-1">{error}</span>
          {!data && <button type="button" onClick={load} className="rounded-lg border border-red-200/20 px-4 py-2">Retry</button>}
        </div>
      )}

      {!data && !error && <p className="mt-10 text-center text-sm text-slate-400">Loading projects…</p>}
      {data?.projects.length === 0 && (
        <div className="mt-5 flex min-h-56 flex-col items-center justify-center rounded-xl border border-dashed border-white/[0.12] p-8 text-center">
          <FolderOpen className="h-7 w-7 text-slate-400" />
          <h2 className="mt-4 text-base font-medium text-slate-300">No projects yet</h2>
          <p className="mt-2 max-w-md text-sm leading-6 text-slate-400">Name one above, then add a Blender project or a video to it.</p>
        </div>
      )}
      {data?.projects.length > 0 && (
        <ul className="mt-5 grid gap-3 md:grid-cols-2">
          {data.projects.map((item) => (
            <li key={item.project_id}>
              <button type="button" onClick={() => onNavigate(`/app/projects/${item.project_id}`)} className="group flex h-full w-full items-start justify-between gap-4 rounded-xl border border-white/12 bg-ink-900 p-5 text-left transition-colors hover:border-cyan-300/30">
                <span className="min-w-0">
                  <span className="block break-words text-base font-semibold text-slate-100">{item.name}</span>
                  <span className="mt-2 block text-sm leading-6 text-slate-400">{count(item.files, 'file')}, {formatBytes(item.stored_bytes)} · {count(item.jobs, 'job')} · {formatMicros(item.spent_micros)} spent</span>
                  <span className={`mt-1 block text-[13px] ${item.status === 'deleting' ? 'text-amber-300' : 'text-slate-400'}`}>{item.status === 'deleting' ? 'Deletion not finished. Open it to continue.' : item.last_job_at ? `Last job ${formatRenderDate(item.last_job_at)}` : `Created ${formatRenderDate(item.created_at)}`}</span>
                </span>
                <ChevronRight className="mt-1 h-4 w-4 shrink-0 text-slate-400 transition-transform group-hover:translate-x-0.5" />
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
