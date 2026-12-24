import React, { useEffect, useState } from 'react';
import { Menu, X } from 'lucide-react';
import Logo from './Logo';
const LINKS = [
    ['How it works', '#how'],
    ['What’s built', '#features'],
    ['Example prices', '#marketplace'],
    ['For GPU owners', '#/provider'],
];
const consoleUrl = import.meta.env.BASE_URL + '#/app';
const Nav = () => {
    const [scrolled, setScrolled] = useState(false);
    const [open, setOpen] = useState(false);
    useEffect(() => {
        const on = () => setScrolled(window.scrollY > 24);
        const onKey = (event) => event.key === 'Escape' && setOpen(false);
        addEventListener('scroll', on, { passive: true });
        addEventListener('keydown', onKey);
        on();
        return () => {
            removeEventListener('scroll', on);
            removeEventListener('keydown', onKey);
        };
    }, []);
    return (<header className={`fixed inset-x-0 top-0 z-[60] text-white transition-colors duration-300 ${scrolled || open ? 'bg-ink-950' : 'bg-transparent'}`}>
      <nav aria-label="Main" className="shell flex h-[72px] items-center justify-between gap-6">
        <a href="#top" className="flex items-center gap-3 text-lg font-bold tracking-tight">
          <Logo className="h-9 w-9"/> GPUOrbit
        </a>
        <div className="hidden items-center gap-8 lg:flex">
          {LINKS.map(([label, href]) => (<a key={href} href={href} className="py-3 text-[15px] font-medium text-white/85 decoration-coral-500 decoration-2 underline-offset-8 hover:text-white hover:underline">{label}</a>))}
        </div>
        <div className="flex items-center gap-2">
          <a href={consoleUrl} className="btn !min-h-11 bg-white !px-5 text-ink-950 hover:bg-ice">Open console</a>
          <button type="button" className="grid h-11 w-11 place-items-center rounded-full border-2 border-white/40 lg:hidden" aria-label={open ? 'Close menu' : 'Open menu'} aria-expanded={open} aria-controls="mobile-menu" onClick={() => setOpen((value) => !value)}>
            {open ? <X className="h-5 w-5"/> : <Menu className="h-5 w-5"/>}
          </button>
        </div>
      </nav>
      {open && (<div id="mobile-menu" className="shell grid pb-5 lg:hidden">
          {LINKS.map(([label, href]) => (<a key={href} href={href} onClick={() => setOpen(false)} className="border-t border-white/15 py-4 text-lg font-medium">{label}</a>))}
        </div>)}
    </header>);
};
export default Nav;
