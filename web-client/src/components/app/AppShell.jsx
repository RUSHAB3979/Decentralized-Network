import React, { useEffect, useRef, useState } from 'react';
import {
  Activity,
  Bell,
  BrainCircuit,
  Clapperboard,
  FolderOpen,
  Gamepad2,
  LayoutDashboard,
  Menu,
  MonitorUp,
  Search,
  Server,
  WalletCards,
  X,
} from 'lucide-react';
import Logo from '../Logo';

const NAV_ITEMS = [
  { label: 'Overview', route: '/app', icon: LayoutDashboard },
  { label: 'Projects', route: '/app/projects', icon: FolderOpen },
  { label: 'Render & media', route: '/app/render', icon: Clapperboard },
  { label: 'Model APIs', route: '/app/models', icon: BrainCircuit },
  { label: 'Workstations', route: '/app/workstations', icon: MonitorUp },
  { label: 'Cloud gaming', route: '/app/gaming', icon: Gamepad2 },
];

const ACCOUNT_ITEMS = [
  { label: 'Provider console', route: '/provider', icon: Server },
  { label: 'Usage & billing', route: '/app/billing', icon: WalletCards },
];

const routeIsActive = (currentRoute, route) => {
  if (route === '/app') return currentRoute === '/app';
  return currentRoute.startsWith(route);
};

const AppShell = ({ currentRoute, onNavigate, children, session }) => {
  const [mobileOpen, setMobileOpen] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [notificationsOpen, setNotificationsOpen] = useState(false);
  const [profileOpen, setProfileOpen] = useState(false);
  const [signingOut, setSigningOut] = useState(false);

  const account = session?.user ?? null;
  // Initials from the display name if there is one, otherwise the email. Falls
  // back to a dash rather than empty so the avatar never collapses to a blank
  // circle that looks like a loading state that never finished.
  const initials = (() => {
    const source = account?.display_name || account?.email || '';
    const letters = source.trim().split(/[\s@._-]+/).filter(Boolean).slice(0, 2);
    return letters.length ? letters.map((part) => part[0].toUpperCase()).join('') : '—';
  })();

  const signOut = async () => {
    setSigningOut(true);
    try {
      await session?.logout?.();
      // Land on the public page, not on /login. Being bounced straight to a
      // login form after choosing to sign out reads as the sign-out having
      // failed.
      navigate('/');
    }
    finally {
      setSigningOut(false);
    }
  };
  const searchRef = useRef(null);
  const searchableItems = [...NAV_ITEMS, ...ACCOUNT_ITEMS];
  const searchResults = searchableItems.filter((item) => item.label.toLowerCase().includes(query.toLowerCase()));

  useEffect(() => {
    const focusSearch = (event) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        searchRef.current?.focus();
        setSearchOpen(true);
      }
      if (event.key === 'Escape') {
        setSearchOpen(false);
        setNotificationsOpen(false);
        setProfileOpen(false);
      }
    };
    window.addEventListener('keydown', focusSearch);
    return () => window.removeEventListener('keydown', focusSearch);
  }, []);

  const navigate = (route) => {
    setMobileOpen(false);
    setSearchOpen(false);
    setQuery('');
    setNotificationsOpen(false);
    setProfileOpen(false);
    onNavigate(route);
  };

  const NavButton = ({ item }) => {
    const active = routeIsActive(currentRoute, item.route);
    return (
      <button
        type="button"
        onClick={() => navigate(item.route)}
        aria-current={active ? 'page' : undefined}
        className={`group flex w-full items-center gap-3 rounded-xl px-3.5 py-3 text-left text-[15px] transition-colors ${
          active
            ? 'bg-white text-ink-950'
            : 'text-white/85 hover:bg-white/12 hover:text-white'
        }`}
      >
        <item.icon className={`h-5 w-5 ${active ? 'text-cobalt-500' : ''}`} />
        <span className="font-semibold">{item.label}</span>
      </button>
    );
  };

  const sidebar = (
    <div className="flex h-full flex-col overflow-y-auto text-white">
      <button type="button" onClick={() => navigate('/')} className="flex h-[72px] shrink-0 items-center gap-3 px-5 text-left">
        <Logo className="h-9 w-9" />
        <span className="flex flex-col leading-none">
          <span className="text-lg font-bold tracking-tight">GPUOrbit</span>
        </span>
      </button>

      <div className="px-3 py-5">
        <p className="px-3 text-sm font-medium text-white/75">Run something</p>
        <div className="mt-2 space-y-1">
          {NAV_ITEMS.map((item) => <NavButton key={item.route} item={item} />)}
        </div>
      </div>

      <div className="px-3 pb-5">
        <p className="px-3 text-sm font-medium text-white/75">Account</p>
        <div className="mt-2 space-y-1">
          {ACCOUNT_ITEMS.map((item) => <NavButton key={item.route} item={item} />)}
        </div>
      </div>

      <div className="mt-auto p-4">
        <div className="rounded-2xl bg-ink-950/45 p-4">
          <div className="flex items-center gap-2 text-sm font-semibold">
            <Activity className="h-4 w-4 text-emerald-300" />
            Pilot console
          </div>
          <p className="mt-2 text-[13px] leading-5 text-white/85">Models, renders, sessions and billing are connected. Prices are test credits, and live sessions are for pilot accounts.</p>
        </div>
      </div>
    </div>
  );

  return (
    <div className="min-h-screen bg-ink-950 text-slate-100">
      <aside className="fixed inset-y-0 left-0 z-40 hidden w-[256px] bg-cobalt-600 md:block">
        {sidebar}
      </aside>

      {mobileOpen && (
        <div className="fixed inset-0 z-50 md:hidden">
          <button type="button" aria-label="Close navigation" className="absolute inset-0 bg-black/75 backdrop-blur-xs" onClick={() => setMobileOpen(false)} />
          <aside className="relative h-full w-[290px] bg-cobalt-600 shadow-2xl">
            <button type="button" aria-label="Close navigation" onClick={() => setMobileOpen(false)} className="absolute right-3 top-3.5 z-10 grid h-11 w-11 place-items-center rounded-full text-white hover:bg-white/12">
              <X className="h-4 w-4" />
            </button>
            {sidebar}
          </aside>
        </div>
      )}

      <div className="md:pl-[256px]">
        <header className="sticky top-0 z-30 flex h-[72px] items-center gap-4 border-b border-white/12 bg-ink-950 px-4 sm:px-7">
          <button type="button" aria-label="Open navigation" onClick={() => setMobileOpen(true)} className="grid h-11 w-11 place-items-center rounded-full border border-white/20 text-white md:hidden">
            <Menu className="h-4 w-4" />
          </button>
          <div className="relative hidden max-w-md flex-1 sm:block">
            <Search className="pointer-events-none absolute left-4 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
            <input ref={searchRef} value={query} onChange={(event) => { setQuery(event.target.value); setSearchOpen(true); }} onFocus={() => setSearchOpen(true)} onBlur={() => window.setTimeout(() => setSearchOpen(false), 100)} onKeyDown={(event) => { if (event.key === 'Enter' && searchResults[0]) navigate(searchResults[0].route); }} aria-label="Search marketplace" placeholder="Go to a page…" className="h-11 w-full rounded-full border border-white/15 bg-ink-900 pl-11 pr-20 text-sm text-slate-100 outline-hidden placeholder:text-slate-400 focus:border-coral-500" />
            <kbd className="absolute right-4 top-1/2 -translate-y-1/2 font-mono text-[13px] text-slate-400">Ctrl K</kbd>
            {searchOpen && (
              <div className="absolute left-0 right-0 top-13 z-50 rounded-2xl border border-white/15 bg-ink-850 p-2 shadow-2xl shadow-black/50">
                <p className="px-3 py-2 text-[13px] text-slate-400">Pages</p>
                {searchResults.length ? searchResults.map((item) => <button key={item.route} type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => navigate(item.route)} className="flex w-full items-center gap-3 rounded-lg px-3 py-3 text-left text-[15px] text-slate-200 hover:bg-white/10 hover:text-white"><item.icon className="h-4 w-4 text-slate-400" />{item.label}</button>) : <p className="px-3 py-5 text-center text-sm text-slate-300">No matching console page</p>}
              </div>
            )}
          </div>
          <div className="ml-auto flex items-center gap-2.5">
            <span className="hidden items-center gap-2 rounded-full bg-ink-850 px-4 py-2 text-[13px] font-medium text-slate-200 sm:inline-flex">
              <span className="h-2 w-2 rounded-full bg-emerald-400" /> Prototype
            </span>
            <button type="button" aria-label="Notifications" aria-expanded={notificationsOpen} onClick={() => { setNotificationsOpen((value) => !value); setProfileOpen(false); }} className="grid h-11 w-11 place-items-center rounded-full bg-ink-850 text-slate-200 transition-colors hover:bg-ink-800 hover:text-white">
              <Bell className="h-5 w-5" />
            </button>
            <button type="button" aria-label="Open account menu" aria-expanded={profileOpen} onClick={() => { setProfileOpen((value) => !value); setNotificationsOpen(false); }} className="flex h-11 w-11 items-center justify-center rounded-full bg-coral-500 text-sm font-bold text-ink-950">{initials}</button>
            {notificationsOpen && <div className="absolute right-16 top-[60px] w-72 rounded-2xl border border-white/15 bg-ink-850 p-4 shadow-2xl shadow-black/50"><p className="text-[15px] font-semibold">Notifications</p><div className="mt-3 rounded-xl bg-ink-950 p-4"><p className="text-sm text-slate-200">Nothing here yet.</p><p className="mt-1 text-[13px] text-slate-400">Notifications are not connected to the server.</p></div></div>}
            {profileOpen && <div className="absolute right-4 top-[60px] w-64 rounded-2xl border border-white/15 bg-ink-850 p-3 shadow-2xl shadow-black/50">
              <div className="border-b border-white/12 px-2 pb-3">
                <p className="truncate text-[15px] font-semibold">{account?.display_name || account?.email || 'Signed in'}</p>
                {account?.display_name && <p className="mt-1 truncate text-[13px] text-slate-400">{account.email}</p>}
              </div>
              <button type="button" onClick={() => navigate('/')} className="mt-2 w-full rounded-lg px-3 py-3 text-left text-sm text-slate-200 hover:bg-white/10 hover:text-white">Return to landing page</button>
              <button type="button" onClick={signOut} disabled={signingOut} className="w-full rounded-lg px-3 py-3 text-left text-sm text-rose-200 hover:bg-rose-500/20 disabled:opacity-50">{signingOut ? 'Signing out…' : 'Sign out'}</button>
            </div>}
          </div>
        </header>
        <main className="min-h-[calc(100vh-72px)]">{children}</main>
      </div>
    </div>
  );
};

export default AppShell;
