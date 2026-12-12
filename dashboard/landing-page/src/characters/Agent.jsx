import { useId } from 'react'
import { BRAND as B } from './palette'

/*
 * Lumen, the Propview agent. Not a robot: the Propview mark come to life, an
 * arched doorway with its light on. Ribbon arms gesture and handle things, the
 * voice shows as a waveform in its chest, and it floats on its own pool of light.
 * Artboard 240 x 320.
 */
export default function Agent({ className = '', ...rest }) {
  const uid = useId().replace(/:/g, '')
  const glow = `pv-agent-glow-${uid}`
  const core = `pv-agent-core-${uid}`
  return (
    <svg viewBox="0 0 240 320" className={`pv-char pv-char--agent ${className}`} aria-hidden="true" {...rest}>
      <defs>
        <radialGradient id={glow} cx="50%" cy="55%" r="50%">
          <stop offset="0%" stopColor={B.lamp} stopOpacity="0.55" />
          <stop offset="100%" stopColor={B.lamp} stopOpacity="0" />
        </radialGradient>
        <linearGradient id={core} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={B.lampHot} />
          <stop offset="55%" stopColor={B.lamp} />
          <stop offset="100%" stopColor={B.ember} />
        </linearGradient>
      </defs>

      <ellipse data-part="halo" cx="120" cy="170" rx="118" ry="140" fill={`url(#${glow})`} />
      <ellipse data-part="pool" cx="120" cy="306" rx="70" ry="9" fill={B.lamp} opacity="0.35" />

      <g data-part="body" data-pivot="120 296">
        {/* Ribbon arms, behind the door frame */}
        <g data-part="arm-l.upper" data-pivot="62 190">
          <path d="M62 190 Q40 200 34 226" fill="none" stroke={B.lamp} strokeWidth="7" strokeLinecap="round" />
          <g data-part="arm-l.lower" data-pivot="34 226">
            <path d="M34 226 Q30 246 38 262" fill="none" stroke={B.lamp} strokeWidth="7" strokeLinecap="round" />
            <circle data-part="hand-l" cx="38" cy="264" r="7" fill={B.lampHot} />
          </g>
        </g>
        <g data-part="arm-r.upper" data-pivot="178 190">
          <path d="M178 190 Q200 200 206 226" fill="none" stroke={B.lamp} strokeWidth="7" strokeLinecap="round" />
          <g data-part="arm-r.lower" data-pivot="206 226">
            <path d="M206 226 Q210 246 202 262" fill="none" stroke={B.lamp} strokeWidth="7" strokeLinecap="round" />
            <circle data-part="hand-r" cx="202" cy="264" r="7" fill={B.lampHot} />
          </g>
        </g>

        {/* The doorway: chalk frame, lit interior */}
        <path d="M58 292 V118 A62 62 0 0 1 182 118 V292 Z" fill={B.chalk} />
        <path d="M70 292 V120 A50 50 0 0 1 170 120 V292 Z" fill={`url(#${core})`} />
        {/* Threshold */}
        <path d="M50 292 h140 v8 h-140 z" fill={B.chalk} />

        {/* Face */}
        <g data-part="face">
          <g data-part="eyes">
            <ellipse data-part="eye-l" cx="104" cy="150" rx="7" ry="10" fill={B.midnight} />
            <ellipse data-part="eye-r" cx="136" cy="150" rx="7" ry="10" fill={B.midnight} />
            <circle cx="106.5" cy="146" r="2.4" fill={B.chalk} />
            <circle cx="138.5" cy="146" r="2.4" fill={B.chalk} />
          </g>
          <path data-part="mouth" d="M110 178 Q120 184 130 178" fill="none" stroke={B.midnight} strokeWidth="3.2" strokeLinecap="round" />
          <path data-shape="mouth:smile" d="M107 175 Q120 190 133 175" hidden />
          <path data-shape="mouth:talk" d="M112 175 Q120 192 128 175" hidden />
          <path data-shape="mouth:neutral" d="M110 178 Q120 184 130 178" hidden />
          <path data-shape="mouth:hmm" d="M112 180 Q120 177 128 180" hidden />
        </g>

        {/* Voice: five bars in the chest, scaled by the scene when it speaks */}
        <g data-part="voice" fill={B.midnight} opacity="0.55">
          {[100, 110, 120, 130, 140].map((x, i) => (
            <rect key={x} data-part={`bar-${i}`} x={x - 2.5} y="216" width="5" height="22" rx="2.5" />
          ))}
        </g>
      </g>
    </svg>
  )
}
