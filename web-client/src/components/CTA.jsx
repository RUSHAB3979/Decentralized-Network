import React from 'react';
import { ArrowRight } from 'lucide-react';
import LiquidRibbon from './fx/LiquidRibbon';
const CTA = () => (<section id="cta" className="relative overflow-clip bg-coral-500 text-ink-950">
    <LiquidRibbon palette="coral" flow={[.8, .35]} flowSmall={[.75, .4]}/>
    <div className="shell relative flex flex-col gap-8 py-[clamp(3.5rem,6vw,5.5rem)] lg:flex-row lg:items-end lg:justify-between">
      <div>
        <h2 className="display max-w-[18ch] text-[clamp(2rem,4.6vw,3.6rem)]">Look around before launch</h2>
        <p className="mt-5 max-w-[46ch] text-lg leading-relaxed">You can explore the console now. Nothing is charged, and an operator approves each machine before it receives any work.</p>
      </div>
      <div className="flex shrink-0 flex-wrap gap-3">
        <a href={import.meta.env.BASE_URL + '#/app'} className="btn bg-ink-950 text-white hover:bg-ink-800">Open the console <ArrowRight className="h-4 w-4"/></a>
        <a href="#/provider" className="btn border-2 border-ink-950 hover:bg-ink-950/10">Provider console</a>
      </div>
    </div>
  </section>);
export default CTA;
