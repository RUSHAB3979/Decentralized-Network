import React from 'react';
import Logo from './Logo';
const REPO = 'https://github.com/RUSHAB3979/Decentralized-Network';
const app = (route) => import.meta.env.BASE_URL + '#' + route;
// Only real destinations. A link that scrolls to the top is worse than no link.
const COLS = [
    ['Run something', [['Model APIs', app('/app/models')], ['Blender renders', app('/app/render')], ['Workstations', app('/app/workstations')], ['Cloud gaming', app('/app/gaming')]]],
    ['Share a GPU', [['Provider console', app('/provider')], ['Create a provider account', app('/provider/signup')], ['Provider app guide', `${REPO}/blob/main/docs/PROVIDER-APP.md`]]],
    ['Project', [['Source on GitHub', REPO], ['API reference', `${REPO}/blob/main/docs/API.md`], ['Security notes', `${REPO}/blob/main/docs/security/README.md`]]],
];
const Footer = () => (<footer className="bg-ink-950 text-slate-300">
    <div className="shell grid gap-10 py-16 sm:grid-cols-2 lg:grid-cols-[1.5fr_1fr_1fr_1fr]">
      <div>
        <a href="#top" className="inline-flex items-center gap-3 text-xl font-bold text-white"><Logo className="h-10 w-10"/> GPUOrbit</a>
        <p className="mt-4 max-w-xs leading-relaxed text-slate-400">A peer-to-peer GPU network in development. Rentals, billing and payouts are not live yet.</p>
      </div>
      {COLS.map(([head, links]) => (<nav key={head} aria-label={head}>
          <p className="font-bold text-white">{head}</p>
          <ul className="mt-3">
            {links.map(([label, href]) => (<li key={label}><a href={href} className="inline-block py-1.5 text-slate-300 underline-offset-4 hover:text-white hover:underline">{label}</a></li>))}
          </ul>
        </nav>))}
    </div>
    <p className="shell border-t border-white/10 py-6 text-sm text-slate-400">© 2026 GPUOrbit</p>
  </footer>);
export default Footer;
