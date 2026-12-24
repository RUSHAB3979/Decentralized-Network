import React from 'react';
import { ArrowUpRight, BrainCircuit, Clapperboard, Gamepad2, MonitorUp } from 'lucide-react';
const WORKLOADS = [
    { name: 'Model APIs', body: 'Send prompts to open models through one API.', status: 'Working prototype', route: '/app/models', icon: BrainCircuit, tone: 'bg-white text-ink-950 hover:bg-ice', wide: true },
    { name: 'Blender renders', body: 'Upload a project and collect finished frames.', status: 'Pilot accounts', route: '/app/render', icon: Clapperboard, tone: 'bg-coral-500 text-ink-950 hover:bg-coral-400', wide: true },
    { name: 'Workstations', body: 'A creative app on a remote GPU, in your browser.', status: 'Pilot accounts', route: '/app/workstations', icon: MonitorUp, tone: 'bg-ink-900 text-white hover:bg-ink-850' },
    { name: 'Cloud gaming', body: 'Streaming for approved titles.', status: 'Pilot accounts', route: '/app/gaming', icon: Gamepad2, tone: 'bg-ink-900 text-white hover:bg-ink-850' },
];
const GameRail = () => (<section id="workloads" className="scroll-mt-16 bg-cobalt-500 text-white">
    <div className="shell py-[clamp(3.5rem,7vw,6rem)]">
      <h2 className="display text-[clamp(1.8rem,3.6vw,2.9rem)]">Pick something to run</h2>
      <div className="mt-10 grid gap-4 md:grid-cols-6">
        {WORKLOADS.map(({ name, body, status, route, icon: Icon, tone, wide }) => (<a key={name} href={import.meta.env.BASE_URL + '#' + route} className={`group flex flex-col rounded-3xl p-6 transition-colors sm:p-8 md:col-span-3 ${wide ? 'min-h-[230px]' : 'min-h-[170px]'} ${tone}`}>
            <span className="flex items-start justify-between gap-4"><Icon className={wide ? 'h-12 w-12' : 'h-8 w-8'} strokeWidth={1.6}/><span className="rounded-full border-2 border-current/25 px-3 py-1 text-[13px] font-semibold">{status}</span></span>
            <span className="mt-auto flex items-end justify-between gap-4 pt-6">
              <span><span className={`block font-bold tracking-tight ${wide ? 'text-[28px]' : 'text-[22px]'}`}>{name}</span><span className="mt-1 block text-base opacity-85">{body}</span></span>
              <ArrowUpRight className="h-7 w-7 shrink-0 transition-transform group-hover:-translate-y-0.5 group-hover:translate-x-0.5"/>
            </span>
          </a>))}
      </div>
    </div>
  </section>);
export default GameRail;
