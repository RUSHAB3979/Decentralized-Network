import React from 'react';
import { ArrowRight } from 'lucide-react';
import LiquidRibbon from './fx/LiquidRibbon';
import OrbitScene from './fx/OrbitScene';
const consoleUrl = import.meta.env.BASE_URL + '#/app';
const TAG = 'absolute rounded-full bg-ink-950 px-3.5 py-1.5 text-[13px] font-semibold whitespace-nowrap sm:text-sm';
const Hero = () => (<section id="top" className="relative overflow-clip bg-cobalt-500 text-white">
    <LiquidRibbon className="hidden lg:block"/>
    <div className="shell relative grid items-center gap-x-6 pt-28 pb-14 lg:min-h-[min(100svh,860px)] lg:grid-cols-[minmax(0,1fr)_minmax(0,1.12fr)] lg:pt-24 lg:pb-16">
      <div className="relative z-10">
        <h1 className="display text-[clamp(2.4rem,5.2vw,4.4rem)]">Your GPU.<br />Your orbit.</h1>
        <p className="mt-6 max-w-[34rem] text-lg leading-relaxed text-white/90">
          GPUOrbit is building a marketplace for idle graphics cards. Owners share the GPU they already have, and other people use it to run AI models.
        </p>
        <div className="mt-8 flex flex-wrap gap-3">
          <a href={consoleUrl} className="btn-coral">Explore the prototype <ArrowRight className="h-4 w-4"/></a>
          <a href="#/provider" className="btn-line">Share your GPU</a>
        </div>
        <p className="mt-6 max-w-[34rem] text-[15px] text-white">Early prototype. Public rentals and payments are not live yet.</p>
      </div>
      <div className="relative -mr-10 mt-8 sm:mr-0 lg:-mr-16 lg:mt-0">
        {/* Stacked layouts keep the fluid behind the picture, so it never crosses the text above it. */}
        <LiquidRibbon className="!-left-5 !h-[calc(100%+3.5rem)] !w-screen sm:!left-[calc(50%-50vw)] lg:hidden" flow={[.8, .46]} flowSmall={[.8, .5]}/>
        <OrbitScene className="relative h-auto w-full"/>
        <span className={`${TAG} left-[2%] -top-2 sm:top-[4%]`}>You send a prompt</span>
        <span className={`${TAG} bottom-[1%] left-[36%]`}>Someone’s GPU answers</span>
      </div>
    </div>
  </section>);
export default Hero;
