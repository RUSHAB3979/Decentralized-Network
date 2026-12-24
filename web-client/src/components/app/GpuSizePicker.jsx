import React, { useEffect, useState } from 'react';
import { CheckCircle2 } from 'lucide-react';
import { countRenderMachines } from '../../services/renderApi';

const SIZES = [
  { mb: 0, label: 'Any machine', hint: 'May have no GPU, so it can be slow' },
  { mb: 8_000, label: '8 GB or more', hint: 'Simple scenes' },
  { mb: 12_000, label: '12 GB or more', hint: 'Most scenes' },
  { mb: 16_000, label: '16 GB or more', hint: 'Many large textures' },
  { mb: 24_000, label: '24 GB or more', hint: 'Very heavy scenes' },
];

const availability = (online) => {
  if (online === undefined) return '';
  return online ? `${online} online` : 'None online now';
};

export default function GpuSizePicker({ value, onChange, blenderVersion, disabled }) {
  const [counts, setCounts] = useState({});

  useEffect(() => {
    let mounted = true;
    setCounts({});
    // The choice works without the counts, so a failure only hides them.
    countRenderMachines(blenderVersion).then(({ sizes }) => {
      if (mounted) setCounts(Object.fromEntries(sizes.map((size) => [size.min_vram_mb, size.online])));
    }).catch(() => {});
    return () => { mounted = false; };
  }, [blenderVersion]);

  return (
    <fieldset disabled={disabled} className="mt-5">
      <legend className="sr-only">Graphics memory</legend>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {SIZES.map(({ mb, label, hint }) => (
          <label key={mb} className={`cursor-pointer rounded-xl border p-4 transition-colors focus-within:outline focus-within:outline-2 focus-within:outline-cyan-300 ${value === mb ? 'border-cyan-300/30 bg-cyan-300/[0.045]' : 'border-white/12 bg-black/10 hover:border-white/25'}`}>
            <input type="radio" name="gpu-size" className="sr-only" checked={value === mb} onChange={() => onChange(mb)} />
            <span className="flex items-center justify-between gap-3 text-sm font-medium text-slate-200">{label}{value === mb && <CheckCircle2 className="h-4 w-4 text-cyan-300" />}</span>
            <span className="mt-1 block text-[13px] leading-5 text-slate-400">{hint}</span>
            <span className={`mt-3 block min-h-5 text-[13px] font-medium ${counts[mb] ? 'text-emerald-300' : 'text-amber-300'}`}>{availability(counts[mb])}</span>
          </label>
        ))}
      </div>
      {counts[value] === 0 && <p role="status" className="mt-4 text-[13px] leading-5 text-amber-200">No machine this size with Blender {blenderVersion} is online. You can still submit, and the job waits until one is.</p>}
    </fieldset>
  );
}
