import React, { useEffect, useState } from 'react';
import { ArrowLeft, ArrowRight, Eye, EyeOff, LockKeyhole, Mail, User } from 'lucide-react';
import Logo from './Logo';
import LiquidRibbon from './fx/LiquidRibbon';
import OrbitScene from './fx/OrbitScene';
import { useSession } from '../hooks/useSession';
const baseUrl = import.meta.env.BASE_URL;
const AuthPage = ({ initialMode }) => {
    const [mode, setMode] = useState(initialMode);
    const [showPassword, setShowPassword] = useState(false);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState('');
    const { status, signup, login } = useSession();
    const isSignup = mode === 'signup';

    // Somebody who is already signed in has no business on this page. Sending
    // them to the app rather than rendering a login form avoids the confusing
    // state where signing in "again" appears to do nothing.
    useEffect(() => {
        if (status === 'authenticated') window.location.hash = '/app/models';
    }, [status]);

    const switchMode = (next) => {
        setMode(next);
        setError('');
        window.location.hash = '/' + next;
    };

    const submit = async (event) => {
        event.preventDefault();
        // Read from the form rather than keeping a controlled input per field.
        // Fewer moving parts, and it keeps the password out of React state --
        // which matters because state ends up in devtools and in error reports.
        const data = new FormData(event.currentTarget);
        const email = String(data.get('email') ?? '');
        const password = String(data.get('password') ?? '');
        const displayName = String(data.get('name') ?? '');

        setBusy(true);
        setError('');
        try {
            if (isSignup) await signup({ email, password, displayName });
            else await login({ email, password });
            window.location.hash = '/app/models';
        }
        catch (err) {
            // The server's own wording, not a generic replacement. It already
            // distinguishes "that email already has an account" (409) from
            // "invalid email or password" (401) from a 503, and rewriting those
            // into one message would throw away the only useful part.
            setError(err.message || 'Something went wrong. Try again.');
        }
        finally {
            setBusy(false);
        }
    };
    return (<div className="grid min-h-[100svh] grid-rows-[auto_1fr] bg-ink-950 text-slate-100 lg:grid-rows-1 lg:grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)]">
      <section className="relative overflow-clip bg-cobalt-500 px-5 py-5 text-white sm:px-10 lg:flex lg:flex-col lg:py-8">
        <LiquidRibbon className="hidden lg:block" flow={[.86, .5]} flowSmall={[.86, .5]}/>
        <header className="relative flex items-center justify-between">
          <a href={baseUrl} className="flex items-center gap-3 text-lg font-bold tracking-tight"><Logo className="h-9 w-9"/> GPUOrbit</a>
          <a href={baseUrl} className="flex min-h-11 items-center gap-2 text-[15px] font-medium underline-offset-4 hover:underline lg:hidden"><ArrowLeft className="h-4 w-4"/> Home</a>
        </header>
        <div className="relative hidden flex-1 flex-col justify-center lg:flex">
          <p className="display max-w-[12ch] text-[clamp(2.2rem,3.6vw,3.4rem)]">Borrow a GPU from someone’s desk</p>
          <OrbitScene className="mt-4 h-auto w-[min(100%,640px)]"/>
        </div>
      </section>

      <main className="flex flex-col px-5 py-10 sm:px-10 lg:py-8">
        <a href={baseUrl} className="hidden min-h-11 items-center gap-2 self-end text-[15px] font-medium text-slate-300 underline-offset-4 hover:text-white hover:underline lg:flex"><ArrowLeft className="h-4 w-4"/> Back to home</a>
        <div className="mx-auto my-auto w-full max-w-[420px]">
          <h1 className="display text-3xl text-white">{isSignup ? 'Create your account' : 'Welcome back'}</h1>
          <p className="mt-3 text-base text-slate-300">{isSignup ? 'Use it to create API keys and send jobs.' : 'Sign in to your customer account.'}</p>

          <div className="mt-8 grid grid-cols-2 rounded-full bg-ink-850 p-1" role="group" aria-label="Sign in or sign up">
            {[['login', 'Sign in'], ['signup', 'Sign up']].map(([id, label]) => (<button key={id} type="button" aria-pressed={mode === id} onClick={() => switchMode(id)} className={'min-h-11 rounded-full text-[15px] font-semibold transition-colors ' + (mode === id ? 'bg-white text-ink-950' : 'text-slate-300 hover:text-white')}>{label}</button>))}
          </div>

          <form onSubmit={submit} className="mt-7 space-y-5">
            {isSignup && (<label className="auth-field"><span>Display name</span><div><User className="h-4 w-4"/><input name="name" autoComplete="name" required placeholder="Your name"/></div></label>)}
            <label className="auth-field"><span>Email address</span><div><Mail className="h-4 w-4"/><input name="email" type="email" autoComplete="email" required placeholder="you@example.com"/></div></label>
            <label className="auth-field">
              <span>Password</span>
              <div>
                <LockKeyhole className="h-4 w-4"/>
                <input name="password" type={showPassword ? 'text' : 'password'} autoComplete={isSignup ? 'new-password' : 'current-password'} required minLength={isSignup ? 10 : 1} placeholder={isSignup ? 'At least 10 characters' : 'Enter your password'}/>
                <button type="button" onClick={() => setShowPassword((value) => !value)} aria-label={showPassword ? 'Hide password' : 'Show password'} className="-mr-3 grid h-11 w-11 place-items-center text-slate-300 hover:text-white">
                  {showPassword ? <EyeOff className="h-5 w-5"/> : <Eye className="h-5 w-5"/>}
                </button>
              </div>
            </label>
            {isSignup && (<label className="flex items-start gap-3 text-sm leading-6 text-slate-300">
                <input type="checkbox" required className="mt-1 h-4 w-4 accent-coral-500"/>
                <span>I agree to the <a href="#terms" className="text-white underline underline-offset-2">Terms</a> and <a href="#privacy" className="text-white underline underline-offset-2">Privacy Policy</a>.</span>
              </label>)}
            <button type="submit" disabled={busy} className="btn-coral w-full disabled:cursor-not-allowed disabled:opacity-60">
              {busy
                ? (isSignup ? 'Creating account…' : 'Signing in…')
                : (isSignup ? 'Create account' : 'Sign in')}
              {!busy && <ArrowRight className="h-4 w-4"/>}
            </button>
            {error && (<p role="alert" className="rounded-xl border border-rose-400/40 bg-rose-500/15 px-4 py-3 text-sm leading-6 text-rose-100">{error}</p>)}
          </form>

          {!isSignup && <p className="mt-6 text-sm text-slate-400">Need a password reset? Contact your pilot administrator.</p>}
          <p className="mt-6 border-t border-white/12 pt-6 text-[15px] text-slate-300">Sharing a GPU instead? <a href="#/provider" className="font-semibold text-white underline underline-offset-4">Go to the provider console</a></p>
        </div>
      </main>
    </div>);
};
export default AuthPage;
