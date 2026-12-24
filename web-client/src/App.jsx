import React, { useEffect, useState } from 'react';
import Nav from './components/Nav';
import Hero from './components/Hero';
import HowItWorks from './components/HowItWorks';
import Features from './components/Features';
import Marketplace from './components/Marketplace';
import GameRail from './components/GameRail';
import CTA from './components/CTA';
import Footer from './components/Footer';
import AuthPage from './components/AuthPage';
import AppShell from './components/app/AppShell';
import MarketplaceDashboard from './components/app/MarketplaceDashboard';
import ProjectsPage from './components/app/ProjectsPage';
import ProjectPage from './components/app/ProjectPage';
import RenderJobPage from './components/app/RenderJobPage';
import RenderJobsPage from './components/app/RenderJobsPage';
import RenderJobDetailPage from './components/app/RenderJobDetailPage';
import ModelApiPage from './components/app/ModelApiPage';
import LiveSessionsPage from './components/app/LiveSessionsPage';
import SessionStage from './components/app/SessionStage';
import ProviderConsolePage from './components/app/ProviderConsolePage';
import BillingPage from './components/app/BillingPage';
import { useSession } from './hooks/useSession';
/**
 * GPUOrbit. Art direction: flat cobalt, ink, ice and coral colour fields with one
 * illustrated orbit scene. Unbounded for headings, Space Grotesk for text, and
 * JetBrains Mono only for code, ids and model names. Tokens live in index.css.
 */
const App = () => {
    const basePath = import.meta.env.BASE_URL.replace(/\/$/, '');
    const getRoute = () => {
        if (window.location.hash.startsWith('#/')) {
            return window.location.hash.slice(1).replace(/\/$/, '') || '/';
        }
        const pathname = window.location.pathname;
        const relativePath = basePath && pathname.startsWith(basePath)
            ? pathname.slice(basePath.length)
            : pathname;
        return relativePath.replace(/\/$/, '') || '/';
    };
    const [route, setRoute] = useState(getRoute);
    // Called unconditionally, before any early return: React requires hooks to
    // run in the same order on every render, and the /login branch below returns
    // early.
    const session = useSession();
    useEffect(() => {
        const syncRoute = () => setRoute(getRoute());
        window.addEventListener('hashchange', syncRoute);
        window.addEventListener('popstate', syncRoute);
        return () => {
            window.removeEventListener('hashchange', syncRoute);
            window.removeEventListener('popstate', syncRoute);
        };
    }, []);
    const navigate = (nextRoute) => {
        window.location.hash = nextRoute;
        setRoute(nextRoute);
        window.scrollTo({ top: 0, behavior: 'auto' });
    };
    if (route === '/login' || route === '/signup') {
        return <AuthPage initialMode={route === '/signup' ? 'signup' : 'login'}/>;
    }
    if (['/provider', '/provider/login', '/provider/signup', '/app/provider'].includes(route)) {
        return <ProviderConsolePage route={route} onNavigate={navigate}/>;
    }
    if (route.startsWith('/app')) {
        // The dashboard reads the signed-in account's keys, so rendering it for
        // an anonymous visitor means every panel 401s. Three states, not two:
        // 'loading' must not render the app *or* bounce to login, because the
        // stored token has not been checked yet and doing either produces a
        // visible flash of the wrong page on every reload.
        if (session.status === 'loading') {
            return (<div className="grid min-h-[100svh] place-items-center bg-ink-950 text-slate-300">
        <p className="text-base">Restoring session…</p>
      </div>);
        }
        if (session.status === 'anonymous') {
            return <AuthPage initialMode="login"/>;
        }
        if (session.status === 'error') {
            // The session may be perfectly valid; we could not check it. Saying
            // "signed out" here would be a guess, and the wrong one -- it would
            // send someone to re-enter a password that is not the problem.
            return (<div className="grid min-h-[100svh] place-items-center bg-ink-950 px-6 text-center">
        <div className="max-w-md">
          <h1 className="display text-2xl text-white">We can’t reach the server</h1>
          <p className="mt-4 text-base leading-7 text-slate-300">{session.error}</p>
          <p className="mt-2 text-base leading-7 text-slate-400">Your session has not been ended — this is a connection problem. Start the orchestrator and try again.</p>
          <button type="button" onClick={session.refresh} className="btn-coral mt-7">Retry</button>
        </div>
      </div>);
        }

        let page = <MarketplaceDashboard onNavigate={navigate}/>;
        if (route === '/app/render') page = <RenderJobPage onNavigate={navigate}/>;
        if (route === '/app/render/jobs') page = <RenderJobsPage onNavigate={navigate}/>;
        if (route.startsWith('/app/render/jobs/')) {
            const jobId = route.slice('/app/render/jobs/'.length);
            page = <RenderJobDetailPage jobId={jobId} onNavigate={navigate}/>;
        }
        const fileId = route.match(/^\/app\/render\/files\/(fil_[0-9a-f]{32})$/)?.[1];
        if (fileId) page = <RenderJobPage key={fileId} fileId={fileId} onNavigate={navigate}/>;
        if (route === '/app/projects') page = <ProjectsPage onNavigate={navigate}/>;
        const projectId = route.match(/^\/app\/projects\/(prj_[0-9a-f]{32})$/)?.[1];
        if (projectId) page = <ProjectPage key={projectId} projectId={projectId} onNavigate={navigate}/>;
        if (route === '/app/models') page = <ModelApiPage onNavigate={navigate}/>;
        if (route === '/app/workstations') page = <LiveSessionsPage key="workstation" kind="workstation" onNavigate={navigate}/>;
        if (route === '/app/gaming') page = <LiveSessionsPage key="game" kind="game" onNavigate={navigate}/>;
        const sessionId = route.match(/^\/app\/sessions\/(ses_[0-9a-f]{32})$/)?.[1];
        if (sessionId) page = <SessionStage key={sessionId} sessionId={sessionId} onNavigate={navigate}/>;
        if (route === '/app/billing') page = <BillingPage/>;
        return <AppShell currentRoute={route} onNavigate={navigate} session={session}>{page}</AppShell>;
    }
    return (<div className="relative min-h-screen bg-ink-950">
    <Nav />
    <main>
      <Hero />
      <HowItWorks />
      <Features />
      <Marketplace />
      <GameRail />
      <CTA />
    </main>
    <Footer />
  </div>);
};
export default App;
