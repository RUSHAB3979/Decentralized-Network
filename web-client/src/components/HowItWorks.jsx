import React from 'react';
const CHIP = 'rounded-lg px-3 py-2 font-mono text-[13px]';
// Small working pictures of each step rather than icons. The values are samples.
const PromptArt = () => (<div className="grid w-full max-w-[290px] gap-2">
    <p className={`${CHIP} bg-ink-900 text-cobalt-300`}>POST /v1/chat/completions</p>
    <p className="ml-8 rounded-2xl rounded-br-sm bg-coral-500 px-4 py-3 text-[15px] font-medium text-ink-950">Summarise this email in one line.</p>
  </div>);
const QueueArt = () => (<ol className="grid w-full max-w-[290px] gap-2">
    {[['tinyllama', 'Being claimed', 'bg-cobalt-500 text-white'], ['llama3.1:8b', 'Waiting', 'bg-white text-ink-900'], ['tinyllama', 'Waiting', 'bg-white/60 text-ink-900']].map(([model, state, tone], i) => (<li key={i} className={`flex items-center justify-between gap-3 rounded-lg px-3.5 py-2.5 text-[13px] ${tone}`}><span className="font-mono">{model}</span><span className="font-medium">{state}</span></li>))}
  </ol>);
const RunArt = () => (<div className="w-full max-w-[290px] rounded-xl bg-ink-900 p-4 text-white">
    <p className="flex justify-between gap-3 text-[13px]"><span className="font-semibold">RTX 4070 Ti</span><span className="text-emerald-300">Running</span></p>
    <div className="mt-3 h-2.5 rounded-full bg-ink-800"><div className="h-full w-[72%] rounded-full bg-coral-500"/></div>
    <p className="mt-3 text-[15px] leading-snug text-slate-200">“Your order ships on Friday.”</p>
  </div>);
const STEPS = [
    { title: 'You send a prompt', body: 'Call an OpenAI-style API with your key. The key stops at our server and never reaches the GPU owner.', Art: PromptArt },
    { title: 'It joins a queue', body: 'Any approved machine that is online and already has your model can pick the job up.', Art: QueueArt },
    { title: 'A shared GPU answers', body: 'The owner’s PC runs the model with Ollama and sends the reply back to you.', Art: RunArt },
];
const HowItWorks = () => (<section id="how" className="scroll-mt-16 bg-ice text-ink-900">
    <div className="shell py-[clamp(3.5rem,7vw,6rem)]">
      <h2 className="display text-[clamp(1.8rem,3.6vw,2.9rem)]">How a prompt gets answered</h2>
      <ol className="mt-10 grid gap-10 md:grid-cols-3 md:gap-0">
        {STEPS.map(({ title, body, Art }, i) => (<li key={title} className={`flex flex-col md:px-8 ${i === 0 ? 'md:pl-0' : 'md:border-l-2 md:border-cobalt-500/20'} ${i === 2 ? 'md:pr-0' : ''}`}>
            <div className="flex items-center md:min-h-[150px]"><Art /></div>
            <h3 className="mt-6 text-[22px] font-bold tracking-tight">{title}</h3>
            <p className="mt-2 max-w-[38ch] text-base leading-relaxed text-ink-800">{body}</p>
          </li>))}
      </ol>
    </div>
  </section>);
export default HowItWorks;
