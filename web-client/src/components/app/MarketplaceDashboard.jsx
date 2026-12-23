import React from 'react';
import { ArrowRight, ArrowUpRight, BrainCircuit, CheckCircle2, Clapperboard, Clock3, Gamepad2, MonitorUp } from 'lucide-react';
import OrbitScene from '../fx/OrbitScene';
import { PREVIEW_GPU_OFFERS, PREVIEW_JOBS, WORKLOAD_PRODUCTS } from '../../services/marketplaceData';

const PRODUCT_ICONS = {
  render: Clapperboard,
  models: BrainCircuit,
  workstations: MonitorUp,
  gaming: Gamepad2,
};
// Products you can use now get a colour field; planned ones stay quiet.
const TONES = {
  models: 'bg-white text-ink-950 hover:bg-ice',
  render: 'bg-coral-500 text-ink-950 hover:bg-coral-400',
};
const ORDER = ['models', 'render', 'workstations', 'gaming'];
const PRODUCTS = ORDER.map((id) => WORKLOAD_PRODUCTS.find((product) => product.id === id)).filter(Boolean);

const MarketplaceDashboard = ({ onNavigate }) => (
  <div className="mx-auto max-w-[1320px] px-4 py-6 sm:px-7 lg:py-8">
    <section className="relative overflow-hidden rounded-3xl bg-cobalt-500 px-6 py-9 text-white sm:px-10 sm:py-12">
      <OrbitScene className="pointer-events-none absolute -right-8 top-1/2 hidden w-[430px] -translate-y-1/2 lg:block xl:w-[480px]" />
      <div className="relative max-w-xl">
        <h1 className="display text-[clamp(1.9rem,3.4vw,2.9rem)]">What do you want to run?</h1>
        <p className="mt-4 max-w-md text-lg leading-relaxed text-white/90">
          Send a prompt to an open model or render a Blender project on a GPU someone else is sharing.
        </p>
        <div className="mt-7 flex flex-wrap gap-3">
          <button type="button" onClick={() => onNavigate('/app/models')} className="btn-coral">Open model APIs <ArrowRight className="h-4 w-4" /></button>
          <button type="button" onClick={() => onNavigate('/provider')} className="btn-line">Share your GPU</button>
        </div>
      </div>
    </section>

    <section className="mt-4 grid gap-4 sm:grid-cols-2 xl:grid-cols-4" aria-label="Products">
      {PRODUCTS.map((product) => {
        const Icon = PRODUCT_ICONS[product.id];
        return (
          <button key={product.id} type="button" onClick={() => onNavigate(product.route)} className={`group flex flex-col rounded-3xl p-6 text-left transition-colors ${TONES[product.id] ?? 'bg-ink-850 text-white hover:bg-ink-800'}`}>
            <span className="flex w-full items-start justify-between"><Icon className="h-9 w-9" strokeWidth={1.6} /><ArrowUpRight className="h-5 w-5 transition-transform group-hover:-translate-y-0.5 group-hover:translate-x-0.5" /></span>
            <span className="mt-6 text-[22px] font-bold leading-tight tracking-tight">{product.title}</span>
            <span className="mt-2 text-[15px] leading-relaxed">{product.description}</span>
            <span className="mt-auto pt-5 text-sm font-semibold">{product.eyebrow}</span>
          </button>
        );
      })}
    </section>

    <div className="mt-4 grid gap-4 xl:grid-cols-[1.6fr_1fr]">
      <section className="rounded-3xl bg-ink-900 p-6 sm:p-7">
        <h2 className="text-xl font-bold tracking-tight">Example GPU prices</h2>
        <p className="mt-1 text-sm text-slate-400">Sample data. These are not real offers.</p>
        <ul className="mt-4 divide-y divide-white/12">
          {PREVIEW_GPU_OFFERS.map((offer) => (
            <li key={offer.id} className="flex items-center justify-between gap-4 py-4">
              <div>
                <p className="text-base font-semibold">{offer.gpu} <span className="font-normal text-slate-400">{offer.vram}</span></p>
                <p className="mt-0.5 text-sm text-slate-400">{offer.fit.replace(' · ', ', ')} in {offer.region}</p>
              </div>
              <p className="font-display text-lg font-semibold tabular-nums whitespace-nowrap">{offer.rate}</p>
            </li>
          ))}
        </ul>
      </section>

      <section className="flex flex-col rounded-3xl bg-ink-900 p-6 sm:p-7">
        <h2 className="text-xl font-bold tracking-tight">Example jobs</h2>
        <p className="mt-1 text-sm text-slate-400">Sample records, not your jobs.</p>
        <ul className="mt-4 divide-y divide-white/12">
          {PREVIEW_JOBS.map((job) => (
            <li key={job.id} className="flex items-start gap-3 py-4">
              {job.status === 'completed' ? <CheckCircle2 className="mt-0.5 h-5 w-5 shrink-0 text-emerald-300" /> : <Clock3 className="mt-0.5 h-5 w-5 shrink-0 text-cobalt-300" />}
              <div className="min-w-0"><p className="text-base font-semibold">{job.name}</p><p className="mt-0.5 text-sm text-slate-400">{job.type}. {job.detail.replace(' · ', ', ')}</p></div>
            </li>
          ))}
        </ul>
        <button type="button" onClick={() => onNavigate('/app/render/jobs')} className="btn mt-auto w-full bg-ink-800 text-white hover:bg-cobalt-600">See your render jobs</button>
      </section>
    </div>
  </div>
);

export default MarketplaceDashboard;
