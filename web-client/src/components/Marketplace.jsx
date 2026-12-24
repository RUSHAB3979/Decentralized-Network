import React, { useState } from 'react';
// Example data. The daily figure is always 24 x the hourly rate, so the two
// sides of the toggle can never disagree with each other.
const ROWS = [
    { gpu: 'RTX 3060', vram: 12, fit: 'Blender, SDXL', rate: 0.12 },
    { gpu: 'RTX 4070 Ti', vram: 16, fit: 'Cycles, video AI', rate: 0.24 },
    { gpu: 'RTX 4090', vram: 24, fit: 'LLMs, 4K render', rate: 0.46 },
];
const MAX_RATE = Math.max(...ROWS.map((row) => row.rate));
const MODES = [['rent', 'Rent a GPU'], ['share', 'Share a GPU']];
const Marketplace = () => {
    const [mode, setMode] = useState('rent');
    const rent = mode === 'rent';
    return (<section id="marketplace" className="scroll-mt-16 bg-ink-950">
      <div className="shell grid gap-10 py-[clamp(3.5rem,7vw,6rem)] lg:grid-cols-[minmax(0,1fr)_minmax(0,1.5fr)] lg:items-center lg:gap-16">
        <div>
          <h2 className="display text-[clamp(1.8rem,3.6vw,2.9rem)]">What it could cost</h2>
          <p className="mt-5 max-w-md text-lg leading-relaxed text-slate-300">
            {rent ? 'Pay by the hour for the card that fits the job.' : 'What a customer would pay if your card were rented for a full 24 hours, before any fees.'}
          </p>
          <div className="mt-8 inline-flex rounded-full bg-ink-800 p-1" role="group" aria-label="Price view">
            {MODES.map(([id, label]) => (<button key={id} type="button" aria-pressed={mode === id} onClick={() => setMode(id)} className={`min-h-11 rounded-full px-5 text-[15px] font-semibold transition-colors ${mode === id ? 'bg-white text-ink-950' : 'text-slate-300 hover:text-white'}`}>{label}</button>))}
          </div>
          <p className="mt-6 text-[15px] text-slate-400">Example prices, not real offers.</p>
        </div>
        <ul className="grid gap-8">
          {ROWS.map((row) => (<li key={row.gpu}>
              <div className="flex items-end justify-between gap-4">
                <div><p className="text-xl font-bold">{row.gpu}</p><p className="mt-0.5 text-[15px] text-slate-400">{row.vram} GB, good for {row.fit}</p></div>
                <p className="font-display text-2xl font-semibold tabular-nums whitespace-nowrap sm:text-3xl">${rent ? row.rate.toFixed(2) : (row.rate * 24).toFixed(2)}<span className="ml-1 font-sans text-[15px] font-medium text-slate-400">{rent ? '/hour' : '/day'}</span></p>
              </div>
              <div className="mt-3 h-4 rounded-full bg-ink-850"><div className={`h-full rounded-full transition-colors ${rent ? 'bg-cobalt-400' : 'bg-coral-500'}`} style={{ width: `${(row.rate / MAX_RATE) * 100}%` }}/></div>
            </li>))}
        </ul>
      </div>
    </section>);
};
export default Marketplace;
