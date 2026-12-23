import React, { useId } from 'react';

const BLADES = Array.from({ length: 9 }, (_, i) => i * 40);
const STARS = [[60, 330, 5], [196, 40, 4], [330, 74, 3], [668, 330, 5], [706, 64, 3], [44, 540, 3], [600, 590, 4], [470, 30, 3]];

const Fan = ({ x, y, r = 50 }) => (
  <g transform={`translate(${x} ${y}) scale(${r / 50})`}>
    <circle r="55" fill="#070a20"/>
    <circle r="55" fill="none" stroke="#5262e8" strokeWidth="2.5"/>
    <g className="orbit-fan">
      {BLADES.map((deg) => <path key={deg} d="M-4-11C10-18 20-32 12-48 2-50-10-46-14-40-6-32-6-20-11-9Z" fill="#3646c4" transform={`rotate(${deg})`}/>)}
    </g>
    <circle r="14" fill="#ff7552"/>
    <path d="M-14 0A14 14 0 0 0 14 0Z" fill="#d9532f"/>
  </g>
);

/**
 * The product in one picture: a customer's laptop sends a prompt, and a graphics
 * card orbiting somewhere else answers it. Decorative, so hidden from assistive
 * tech; the page text says the same thing in words.
 */
const OrbitScene = ({ className = '' }) => {
  const id = useId().replaceAll(':', '');
  const url = (name) => `url(#${id}${name})`;
  return (
    <svg viewBox="0 0 740 640" className={className} fill="none" aria-hidden="true" overflow="visible">
      <defs>
        <linearGradient id={`${id}lit`} x1="0" y1="0" x2=".7" y2="1"><stop stopColor="#ffffff"/><stop offset="1" stopColor="#b3bdff"/></linearGradient>
        <linearGradient id={`${id}shroud`} x1="0" y1="0" x2="0" y2="1"><stop stopColor="#26307c"/><stop offset="1" stopColor="#0c1130"/></linearGradient>
        <linearGradient id={`${id}moon`} x1="0" y1="0" x2="1" y2="1"><stop stopColor="#ffb39e"/><stop offset="1" stopColor="#ff7552"/></linearGradient>
        <clipPath id={`${id}planet`}><circle cx="410" cy="330" r="212"/></clipPath>
      </defs>

      {STARS.map(([x, y, r]) => <path key={`${x}-${y}`} d={`M${x} ${y - r * 2}L${x + r * .5} ${y - r * .5} ${x + r * 2} ${y} ${x + r * .5} ${y + r * .5} ${x} ${y + r * 2} ${x - r * .5} ${y + r * .5} ${x - r * 2} ${y} ${x - r * .5} ${y - r * .5}Z`} fill="#a3adff"/>)}

      {/* Far half of both orbits, behind the planet */}
      <path d="M64 330A346 104 0 0 1 756 330" transform="rotate(-18 410 330)" stroke="#8d99ff" strokeWidth="3"/>
      <path d="M90 330A320 92 0 0 1 730 330" transform="rotate(30 410 330)" stroke="#8d99ff" strokeWidth="3"/>

      {/* Planet: shade first, then the lit side offset toward the light (top left) */}
      <g clipPath={url('planet')}>
        <circle cx="410" cy="330" r="212" fill="#7282f7"/>
        <circle cx="372" cy="288" r="216" fill={url('lit')}/>
        <path d="M190 262C280 292 420 232 640 268V304C430 268 300 330 190 298Z" fill="#c9d0ff"/>
        <path d="M190 176C300 200 400 168 560 178V194C420 186 310 220 190 196Z" fill="#dde2ff"/>
        <ellipse cx="498" cy="232" rx="34" ry="24" fill="#aab5ff"/><path d="M464 232A34 24 0 0 1 532 232 36 18 0 0 0 464 232Z" fill="#8b99fb"/>
        <ellipse cx="330" cy="196" rx="20" ry="13" fill="#c3cbff"/><path d="M310 196A20 13 0 0 1 350 196 22 10 0 0 0 310 196Z" fill="#a3afff"/>
        <ellipse cx="560" cy="372" rx="18" ry="16" fill="#6474ec"/>
        {/* Shadow the card throws on the planet */}
        <path d="M196 434L560 356 590 500 226 584Z" fill="#5464e6" opacity=".75"/>
      </g>

      {/* Near half of both orbits */}
      <path d="M64 330A346 104 0 0 0 756 330" transform="rotate(-18 410 330)" stroke="#fff" strokeWidth="3.5"/>
      <path d="M90 330A320 92 0 0 0 730 330" transform="rotate(30 410 330)" stroke="#ff7552" strokeWidth="3.5"/>

      <circle cx="694" cy="484" r="23" fill={url('moon')}/><path d="M694 507A23 23 0 0 0 713 471 27 27 0 0 1 694 507Z" fill="#c9482a"/>

      {/* Prompt on its way, answer on its way back */}
      <path className="orbit-flow" d="M118 232C96 300 116 372 178 428" stroke="#ff7552" strokeWidth="5" strokeLinecap="round" strokeDasharray="2 12"/>
      <path className="orbit-flow" d="M216 408C160 356 142 296 156 236" stroke="#fff" strokeWidth="5" strokeLinecap="round" strokeDasharray="2 12"/>

      {/* Customer laptop */}
      <g className="orbit-bob-late">
        <g transform="translate(46 96) rotate(-7)">
          <rect width="176" height="112" rx="11" fill="#0c1130"/><rect x="1.5" y="1.5" width="173" height="109" rx="9.5" stroke="#6373ff" strokeWidth="3"/>
          <rect x="60" y="17" width="98" height="24" rx="12" fill="#ff7552"/><rect x="72" y="27" width="66" height="4" rx="2" fill="#0c1130"/>
          <rect x="17" y="51" width="118" height="43" rx="12" fill="#2b3ff2"/><rect x="30" y="62" width="88" height="4" rx="2" fill="#fff"/><rect x="30" y="71" width="72" height="4" rx="2" fill="#a3adff"/><rect x="30" y="80" width="42" height="4" rx="2" fill="#a3adff"/>
          <path d="M-18 112H194L206 125Q206 130 200 130H-24Q-30 130-30 125Z" fill="#dde1fa"/><path d="M-30 125H206Q206 130 200 130H-24Q-30 130-30 125Z" fill="#97a2e8"/><rect x="66" y="112" width="44" height="5" rx="2.5" fill="#97a2e8"/>
        </g>
      </g>

      {/* A second provider's tower, further round the orbit */}
      <g className="orbit-bob-late">
        <g transform="translate(600 74) rotate(8)">
          <path d="M84 0L106 11V131L84 144Z" fill="#070a20"/><rect width="84" height="144" rx="7" fill="#1a2152"/><rect x="1.5" y="1.5" width="81" height="141" rx="6" stroke="#6373ff" strokeWidth="2.5"/>
          <rect x="11" y="12" width="62" height="5" rx="2.5" fill="#6373ff"/><rect x="11" y="23" width="40" height="5" rx="2.5" fill="#3646c4"/><circle cx="68" cy="25.500" r="4" fill="#6ee7b7"/>
          <Fan x={42} y={62} r={20}/><Fan x={42} y={110} r={20}/>
        </g>
      </g>

      {/* The graphics card */}
      <g className="orbit-bob">
        <g transform="translate(168 402) rotate(-12)">
          <path d="M52 146H176V162H52Z" fill="#ffd27a"/><path d="M62 146V162M72 146V162M82 146V162M92 146V162M102 146V162M118 146V162M128 146V162M138 146V162M148 146V162M158 146V162M168 146V162" stroke="#0c1130" strokeWidth="2.5"/>
          <rect x="8" y="118" width="364" height="30" rx="5" fill="#1f30d6"/>
          <path d="M14 0H352L380 26V112L362 134H14Q4 134 4 124V10Q4 0 14 0Z" fill={url('shroud')}/>
          <path d="M14 0H352L380 26V32L350 6H14Q4 6 4 14V10Q4 0 14 0Z" fill="#97a2ff"/>
          <path d="M178 6H206L194 134H166Z" fill="#ff7552"/><path d="M212 6H220L208 134H200Z" fill="#fff"/>
          <Fan x={88} y={69}/><Fan x={294} y={69}/>
          <rect x="-13" y="-16" width="16" height="182" rx="3" fill="#eef0ff"/><path d="M-13 146H3V163Q3 166 0 166H-10Q-13 166-13 163Z" fill="#a9b1da"/>
          <path d="M-9 18H-1V46H-9ZM-9 58H-1V86H-9ZM-9 98H-1V126H-9Z" fill="#1a2152"/>
        </g>
      </g>
    </svg>
  );
};
export default OrbitScene;
