import React from 'react';
import { ChevronRight } from 'lucide-react';
import {
  formatRenderDate,
  frameProgressText,
  isVideo,
  RenderStatusBadge,
  renderStatusMessage,
  workloadText,
} from './renderJobUi';

export default function RenderJobCard({ job, onNavigate }) {
  return (
    <button type="button" onClick={() => onNavigate(`/app/render/jobs/${job.job_id}`)} className="group w-full rounded-xl border border-white/12 bg-ink-900 p-5 text-left transition-colors hover:border-cyan-300/20 hover:bg-cyan-300/[0.025] sm:p-6">
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-3"><RenderStatusBadge status={job.status} /><span className="text-[13px] font-medium text-slate-400">{isVideo(job) ? 'Video' : `${job.frame_count} frame${job.frame_count === 1 ? '' : 's'} · ${job.output_format}`}</span></div>
          {job.source_name
            ? <p className="mt-4 break-words text-[15px] font-medium text-slate-200">{job.source_name}</p>
            : <p className="mt-4 break-all font-mono text-sm text-slate-300">{job.job_id}</p>}
          <p className="mt-2 text-sm text-slate-400">Submitted {formatRenderDate(job.created_at)} · {workloadText(job)}</p>
        </div>
        <ChevronRight className="h-4 w-4 shrink-0 text-slate-400 transition-transform group-hover:translate-x-0.5 group-hover:text-cyan-300" />
      </div>
      <div className="mt-5 grid gap-3 border-t border-white/12 pt-4 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <div><p className="text-[13px] font-medium text-slate-400">Progress</p><p className="mt-2 text-sm text-slate-300">{frameProgressText(job)}</p></div>
        <div><p className="text-[13px] font-medium text-slate-400">Current state</p><p className="mt-2 text-sm text-slate-400">{renderStatusMessage(job)}</p></div>
      </div>
    </button>
  );
}
