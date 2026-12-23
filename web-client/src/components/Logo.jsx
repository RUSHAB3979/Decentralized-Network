import React from 'react';
/** GPUOrbit: a compute core with two crossing orbits. The first orbit takes the
 *  surrounding text colour, so the mark works on cobalt, ink and ice alike. */
const Logo = ({ className = '' }) => (
  <svg viewBox="0 0 40 40" className={className} fill="none" aria-hidden="true">
    <ellipse cx="20" cy="20" rx="17.5" ry="8" transform="rotate(-38 20 20)" stroke="currentColor" strokeWidth="2.2"/>
    <ellipse cx="20" cy="20" rx="17.5" ry="8" transform="rotate(38 20 20)" stroke="#ff7552" strokeWidth="2.2"/>
    <rect x="14.5" y="14.5" width="11" height="11" rx="2.6" fill="#0c1130" stroke="currentColor" strokeWidth="2"/>
    <circle cx="6.3" cy="28" r="2.8" fill="currentColor"/>
    <circle cx="33.7" cy="28" r="2.8" fill="#ff7552"/>
  </svg>
);
export default Logo;
