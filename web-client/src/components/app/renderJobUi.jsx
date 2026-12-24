import React from 'react';
import { isTerminalRenderStatus } from '../../services/renderApi';

const STATUS_STYLES = {
  awaiting_upload: 'border-amber-300/20 bg-amber-300/[0.05] text-amber-300',
  queued: 'border-cyan-300/20 bg-cyan-300/[0.05] text-cyan-300',
  running: 'border-violet-300/20 bg-violet-300/[0.05] text-violet-300',
  completed: 'border-emerald-300/20 bg-emerald-300/[0.05] text-emerald-300',
  failed: 'border-red-300/20 bg-red-300/[0.05] text-red-300',
  cancelled: 'border-slate-400/20 bg-slate-400/[0.05] text-slate-400',
};

export const renderStatusLabel = (status) => ({
  awaiting_upload: 'Awaiting upload',
  queued: 'Queued',
  running: 'Running',
  completed: 'Completed',
  failed: 'Failed',
  cancelled: 'Cancelled',
}[status] ?? status?.replaceAll('_', ' ') ?? 'Unknown');

export const RenderStatusBadge = ({ status }) => (
  <span className={`inline-flex rounded-full border px-3 py-1.5 text-[13px] font-medium ${STATUS_STYLES[status] ?? STATUS_STYLES.cancelled}`}>
    {renderStatusLabel(status)}
  </span>
);

export const VIDEO_PRESETS = {
  'mp4-1080p': 'MP4, up to 1080p',
  'mp4-720p': 'MP4, up to 720p, smaller file',
  'hevc-1080p': 'HEVC, up to 1080p, smallest file',
  'upscale-2x': 'AI upscale to double size, up to 4K',
};

export const gpuText = (minVramMb) => (minVramMb ? `${Math.round(minVramMb / 1000)} GB or more` : 'Any machine');

const FRAME_ERRORS = {
  AlreadyLarge: 'This video is already larger than 1080p, so it cannot be doubled.',
  OutOfGpuMemory: 'Not enough graphics memory. Submit the job again with a larger GPU size.',
};
export const frameErrorText = (code) => FRAME_ERRORS[code] ?? code;

export const isVideo = (job) => job?.engine === 'ffmpeg';

export function workloadText(job) {
  if (job.frames_job_id) return `Frames to video, ${job.preset.replace('join-', '')} fps`;
  return isVideo(job) ? `Video: ${VIDEO_PRESETS[job.preset] ?? job.preset}` : `Blender ${job.blender_version} · ${job.engine}`;
}

export function outputText(job) {
  return isVideo(job) ? 'One MP4 file' : `${job.output_format?.toUpperCase()} · frames ${job.frame_start}–${job.frame_end}`;
}

export function frameProgressText(job) {
  if (isVideo(job)) {
    if (job.frames_completed) return job.frames_job_id ? 'Joined' : 'Converted';
    if (job.frames_failed) return isTerminalRenderStatus(job.status) ? 'Failed' : 'Failed, trying again';
    return job.frames_running ? (job.frames_job_id ? 'Joining now' : 'Converting now') : 'Waiting';
  }
  const completed = job?.frames_completed ?? 0;
  const total = job?.frame_count ?? 0;
  const failed = job?.frames_failed ?? 0;
  const running = job?.frames_running ?? 0;
  const parts = [`${completed} of ${total} done`];

  if (failed) {
    parts.push(`${failed} failed${isTerminalRenderStatus(job?.status) ? '' : ' and retrying'}`);
  }
  if (running) parts.push(`${running} rendering now`);
  return parts.join(', ');
}

export function renderStatusMessage(job) {
  if (job?.status === 'awaiting_upload') return 'Waiting for the project file to finish uploading.';
  if (job?.status === 'queued' && job.machines_online === 0) {
    return `No machine online can take this job (Blender ${job.blender_version}, ${job.min_vram_mb ? gpuText(job.min_vram_mb) : 'any GPU size'}). It starts when one comes online. You can also cancel it and choose a smaller size.`;
  }
  if (job?.status === 'queued') return 'Waiting for a free machine.';
  if (job?.status === 'running') return frameProgressText(job);
  if (job?.status === 'completed') return isVideo(job) ? 'The video is ready to download.' : 'Every frame reached a completed state.';
  if (job?.status === 'failed') return job.error_code ? `Failed: ${job.error_code}` : 'The job could not be completed.';
  if (job?.status === 'cancelled' && job.error_code === 'spending_limit_reached') return 'Stopped because it reached your spending limit.';
  if (job?.status === 'cancelled') return 'This job was cancelled. Frames already rendering may still finish.';
  return 'Render status is not available.';
}

export function formatMicros(micros) {
  const dollars = Number(micros) / 1_000_000;
  return dollars > 0 && dollars < 0.01 ? 'under $0.01' : `$${dollars.toFixed(2)}`;
}

export function formatRenderDate(value) {
  if (!value) return 'Not available';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
}

export function formatBytes(value) {
  const bytes = Number(value);
  if (!Number.isFinite(bytes) || bytes < 0) return 'Not available';
  if (bytes < 1024) return `${bytes} B`;
  const units = ['KB', 'MB', 'GB', 'TB'];
  let size = bytes / 1024;
  let unit = units[0];
  for (let index = 1; size >= 1024 && index < units.length; index += 1) {
    size /= 1024;
    unit = units[index];
  }
  return `${size >= 10 ? size.toFixed(1) : size.toFixed(2)} ${unit}`;
}
