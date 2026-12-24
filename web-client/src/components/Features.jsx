import React from 'react';
import { Check } from 'lucide-react';
// Keep this list in step with the code. It is the page's promise to visitors:
// nothing belongs in WORKING until the code path exists end to end.
const WORKING = [
    ['Model inference on a provider’s PC', 'Requests are queued and answered by an approved machine.'],
    ['API keys and usage', 'Create, revoke, and see token counts for each key.'],
    ['Provider accounts', 'Issue enrolment keys, see your machines, and revoke them.'],
    ['Blender frame rendering', 'Limited to accounts enabled for the pilot.'],
    ['Video conversion and upscaling', 'Convert a video, or double its size with a small neural network.'],
    ['Your own model on a rented machine', 'One reviewed model on one PC, for you alone. For pilot accounts.'],
    ['Live streaming to the browser', 'Tested with our own test picture. No games are approved yet.'],
    ['Usage records', 'Every charge is listed, in test credits.'],
];
const NEXT = ['Public rentals', 'Real payments and payouts', 'Sandboxing for untrusted work', 'Approved games and applications'];
const Features = () => (<section id="features" className="scroll-mt-16 bg-white text-ink-900">
    <div className="shell grid gap-12 py-[clamp(3.5rem,7vw,6rem)] lg:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)] lg:gap-16">
      <div>
        <h2 className="display text-[clamp(1.8rem,3.6vw,2.9rem)]">What’s in the prototype</h2>
        <ul className="mt-8 grid gap-x-10 sm:grid-cols-2">
          {WORKING.map(([title, body]) => (<li key={title} className="flex gap-4 border-t-2 border-ice py-6">
              <span className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-cobalt-500 text-white"><Check className="h-4 w-4" strokeWidth={3}/></span>
              <div><h3 className="text-lg font-bold leading-snug">{title}</h3><p className="mt-1.5 leading-relaxed text-ink-800">{body}</p></div>
            </li>))}
        </ul>
      </div>
      <div className="self-start rounded-3xl bg-coral-500 p-7 sm:p-9">
        <h2 className="text-2xl font-bold tracking-tight">Still to build</h2>
        <ul className="mt-4">
          {NEXT.map((item) => (<li key={item} className="border-t-2 border-ink-900/15 py-3 text-lg font-medium">{item}</li>))}
        </ul>
      </div>
    </div>
  </section>);
export default Features;
