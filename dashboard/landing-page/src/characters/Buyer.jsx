import { BUYER as C } from './palette'

/*
 * Meera, the buyer. Three-quarter view facing right.
 * Silhouette: low bun, round gold glasses, long ember coat, stone trousers.
 * Artboard 220 x 500. Rig parts and pivots follow ./README.md.
 */
export default function Buyer({ className = '', ...rest }) {
  return (
    <svg viewBox="0 0 220 500" className={`pv-char ${className}`} aria-hidden="true" {...rest}>
      <g data-part="body">
        {/* Back arm (behind the torso) */}
        <g data-part="arm-b.upper" data-pivot="96 128">
          <path d="M87 122 h19 l-2 84 h-16 z" fill={C.coatShade} />
          <g data-part="arm-b.lower" data-pivot="96 204">
            <path d="M88 202 h16 l-1 68 h-14 z" fill={C.coatShade} />
            <ellipse cx="96" cy="279" rx="7.5" ry="8.5" fill={C.skinShade} />
          </g>
        </g>

        {/* Back leg */}
        <g data-part="leg-b.upper" data-pivot="100 300">
          <path d="M90 292 h21 l-1 94 h-19 z" fill={C.trousersShade} />
          <g data-part="leg-b.lower" data-pivot="100 384">
            <path d="M91 382 h18 l-2 78 h-14 z" fill={C.trousersShade} />
            <path d="M92 458 h16 q16 2 18 12 v4 h-34 z" fill={C.shoe} />
          </g>
        </g>

        {/* Front leg */}
        <g data-part="leg-f.upper" data-pivot="122 300">
          <path d="M112 292 h21 l-1 94 h-19 z" fill={C.trousers} />
          <g data-part="leg-f.lower" data-pivot="122 384">
            <path d="M113 382 h18 l-2 78 h-14 z" fill={C.trousers} />
            <path d="M114 458 h16 q17 2 19 12 v4 h-35 z" fill={C.shoe} />
          </g>
        </g>

        {/* Torso: long open coat over a chalk top */}
        <g data-part="torso">
          <path d="M84 118 Q112 106 140 118 L153 312 Q112 322 71 312 Z" fill={C.coat} />
          <path d="M106 118 L120 118 L124 250 Q114 256 103 250 Z" fill={C.top} />
          <path d="M106 118 L101 178 L112 160 Z" fill={C.coatShade} />
          <path d="M120 118 L126 178 L115 160 Z" fill={C.coatShade} />
          <path d="M71 312 Q112 322 153 312 L151 300 Q112 309 73 300 Z" fill={C.coatShade} />
        </g>

        {/* Head */}
        <g data-part="head" data-pivot="112 112">
          <path d="M105 92 h15 v28 h-15 z" fill={C.skinShade} />
          <circle cx="86" cy="60" r="16" fill={C.hair} />
          <ellipse cx="112" cy="70" rx="25" ry="29" fill={C.skin} />
          <path d="M86 70 Q84 38 112 37 Q139 38 138 64 Q126 50 106 53 Q94 56 88 72 Z" fill={C.hair} />
          <ellipse cx="89" cy="76" rx="5" ry="7" fill={C.skinShade} />
          <circle cx="89" cy="86" r="2.4" fill={C.frames} />
          <path d="M116 77 Q120 84 114 87" fill="none" stroke={C.skinShade} strokeWidth="2" strokeLinecap="round" />
          <g data-part="eyes">
            <ellipse data-part="eye-l" cx="105" cy="73" rx="2.6" ry="3.3" fill={C.hair} />
            <ellipse data-part="eye-r" cx="123" cy="73" rx="2.6" ry="3.3" fill={C.hair} />
          </g>
          <path data-part="brow-l" d="M99 62 Q105 59 111 62" fill="none" stroke={C.hair} strokeWidth="2" strokeLinecap="round" />
          <path data-part="brow-r" d="M117 62 Q123 59 129 62" fill="none" stroke={C.hair} strokeWidth="2" strokeLinecap="round" />
          <path data-shape="brow-l:lift" d="M99 59 Q105 54 111 58" hidden />
          <path data-shape="brow-r:lift" d="M117 58 Q123 54 129 59" hidden />
          <g fill="none" stroke={C.frames} strokeWidth="1.6">
            <circle cx="105" cy="73" r="8" />
            <circle cx="123" cy="73" r="8" />
            <path d="M113 73 h2" />
          </g>
          <path data-part="mouth" d="M107 94 Q113 96 119 94" fill="none" stroke={C.hair} strokeWidth="2.2" strokeLinecap="round" />
          <path data-shape="mouth:smile" d="M106 92 Q113 101 120 92" hidden />
          <path data-shape="mouth:talk" d="M108 92 Q113 103 118 92" hidden />
          <path data-shape="mouth:neutral" d="M107 94 Q113 96 119 94" hidden />
        </g>

        {/* Front arm, holding the phone */}
        <g data-part="arm-f.upper" data-pivot="132 128">
          <path d="M123 122 h19 l-1 86 h-17 z" fill={C.coat} />
          <g data-part="arm-f.lower" data-pivot="133 206">
            <path d="M125 204 h16 l-1 66 h-14 z" fill={C.coat} />
            <path d="M125 262 h15 v8 h-15 z" fill={C.coatShade} />
            <g data-part="hand-f" data-pivot="133 276">
              <g data-part="phone" opacity="0">
                <rect x="121" y="248" width="24" height="42" rx="4.5" fill={C.shoe} />
                <rect data-part="phone-screen" x="123.5" y="252" width="19" height="32" rx="2.5" fill="#34456a" />
                <circle data-part="phone-call" cx="133" cy="276" r="4" fill="#5fbf7a" />
                {/* Ring waves, drawn around the phone and pulsed by the scene */}
                <g data-part="rings" fill="none" stroke={C.frames} strokeWidth="2" strokeLinecap="round" opacity="0">
                  <path d="M150 256 q8 12 0 24" />
                  <path d="M157 250 q12 18 0 36" />
                  <path d="M116 256 q-8 12 0 24" />
                  <path d="M109 250 q-12 18 0 36" />
                </g>
              </g>
              <ellipse cx="133" cy="280" rx="8" ry="9" fill={C.skin} />
            </g>
          </g>
        </g>
      </g>
    </svg>
  )
}
