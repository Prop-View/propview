import { CONSULTANT as C } from './palette'

/*
 * Arjun, the agency's property consultant. Three-quarter view facing right
 * (scenes mirror him to face left). Stone suit, amber tie, short beard, tablet.
 * Artboard 220 x 500.
 */
export default function Consultant({ className = '', ...rest }) {
  return (
    <svg viewBox="0 0 220 500" className={`pv-char ${className}`} aria-hidden="true" {...rest}>
      <g data-part="body">
        <g data-part="arm-b.upper" data-pivot="94 132">
          <path d="M84 126 h21 l-2 86 h-18 z" fill={C.suitShade} />
          <g data-part="arm-b.lower" data-pivot="94 210">
            <path d="M86 208 h17 l-1 66 h-15 z" fill={C.suitShade} />
            <ellipse cx="94" cy="282" rx="8" ry="9" fill={C.skinShade} />
          </g>
        </g>

        <g data-part="leg-b.upper" data-pivot="99 300">
          <path d="M88 292 h22 l-1 94 h-20 z" fill={C.suitShade} />
          <g data-part="leg-b.lower" data-pivot="99 384">
            <path d="M89 382 h19 l-1 78 h-17 z" fill={C.suitShade} />
            <path d="M89 458 h18 q18 2 20 12 v4 h-38 z" fill={C.shoe} />
          </g>
        </g>
        <g data-part="leg-f.upper" data-pivot="123 300">
          <path d="M112 292 h22 l-1 94 h-20 z" fill={C.suit} />
          <g data-part="leg-f.lower" data-pivot="123 384">
            <path d="M113 382 h19 l-1 78 h-17 z" fill={C.suit} />
            <path d="M113 458 h18 q19 2 21 12 v4 h-39 z" fill={C.shoe} />
          </g>
        </g>

        <g data-part="torso">
          <path d="M80 122 Q112 110 144 122 L148 300 Q112 308 76 300 Z" fill={C.suit} />
          <path d="M104 120 L120 120 L117 200 L107 200 Z" fill={C.shirt} />
          <path d="M110 126 L114 126 L117 182 L112 190 L107 182 Z" fill={C.tie} />
          <path d="M104 120 L96 182 L111 150 Z" fill={C.suitShade} />
          <path d="M120 120 L128 182 L113 150 Z" fill={C.suitShade} />
          <circle cx="112" cy="232" r="2.5" fill={C.suitShade} />
        </g>

        <g data-part="head" data-pivot="112 114">
          <path d="M104 94 h16 v28 h-16 z" fill={C.skinShade} />
          <ellipse cx="112" cy="70" rx="25" ry="29" fill={C.skin} />
          <path d="M87 66 Q86 38 113 38 Q138 39 137 62 L131 56 Q114 48 96 54 Q90 58 89 70 Z" fill={C.hair} />
          <path d="M89 76 Q90 100 112 102 Q132 101 136 80 Q132 92 112 92 Q96 92 89 76 Z" fill={C.hair} />
          <ellipse cx="90" cy="76" rx="5" ry="7" fill={C.skinShade} />
          <path d="M117 76 Q121 83 115 86" fill="none" stroke={C.skinShade} strokeWidth="2" strokeLinecap="round" />
          <g data-part="eyes">
            <ellipse data-part="eye-l" cx="105" cy="72" rx="2.6" ry="3.2" fill={C.hair} />
            <ellipse data-part="eye-r" cx="123" cy="72" rx="2.6" ry="3.2" fill={C.hair} />
          </g>
          <path data-part="brow-l" d="M99 62 Q105 60 111 62" fill="none" stroke={C.hair} strokeWidth="2.6" strokeLinecap="round" />
          <path data-part="brow-r" d="M117 62 Q123 60 129 62" fill="none" stroke={C.hair} strokeWidth="2.6" strokeLinecap="round" />
          <path data-shape="brow-l:lift" d="M99 59 Q105 55 111 58" hidden />
          <path data-shape="brow-r:lift" d="M117 58 Q123 55 129 59" hidden />
          <path data-part="mouth" d="M107 90 Q113 91 119 90" fill="none" stroke={C.shirt} strokeWidth="2.2" strokeLinecap="round" />
          <path data-shape="mouth:smile" d="M106 88 Q113 96 120 88" hidden />
          <path data-shape="mouth:talk" d="M108 88 Q113 98 118 88" hidden />
          <path data-shape="mouth:neutral" d="M107 90 Q113 91 119 90" hidden />
        </g>

        <g data-part="arm-f.upper" data-pivot="134 132">
          <path d="M124 126 h21 l-1 88 h-18 z" fill={C.suit} />
          <g data-part="arm-f.lower" data-pivot="135 212">
            <path d="M126 210 h18 l-1 64 h-16 z" fill={C.suit} />
            <path d="M127 266 h16 v8 h-16 z" fill={C.shirt} />
            <g data-part="hand-f" data-pivot="135 280">
              <g data-part="tablet">
                <rect x="118" y="262" width="36" height="48" rx="4" fill={C.tablet} transform="rotate(-8 136 286)" />
                <rect data-part="tablet-screen" x="122" y="266" width="28" height="40" rx="2" fill="#34456a" transform="rotate(-8 136 286)" />
              </g>
              <ellipse cx="135" cy="284" rx="8.5" ry="9.5" fill={C.skin} />
            </g>
          </g>
        </g>
      </g>
    </svg>
  )
}
