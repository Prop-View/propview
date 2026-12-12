import Agent from '../characters/Agent'
import Buyer from '../characters/Buyer'
import Consultant from '../characters/Consultant'
import { BRAND as B } from '../characters/palette'
import { BLOCKS, QA } from './data'

/*
 * The four illustrated worlds of the Propview film. Each scene is layered:
 * env (SVG architecture) → actors (rigged characters) → story UI (bubbles,
 * brief, previews) that lives inside the world rather than on top of it.
 * Positions are CSS variables (story.css) so portrait gets its own composition.
 */

/* Split a line into word spans so dialogue can be revealed at speaking pace. */
export function Say({ children }) {
  return String(children)
    .split(' ')
    .map((w, i) => (
      <span key={i} className="pv-word-say">
        {w}{' '}
      </span>
    ))
}

function Bubble({ who, id, children, className = '' }) {
  return (
    <div className={`pv-bubble pv-bubble--${who} ${className}`} data-bubble={id}>
      <span className="pv-bubble__who">{who === 'agent' ? 'Propview' : 'Meera'}</span>
      <p>
        <Say>{children}</Say>
      </p>
    </div>
  )
}

function Actor({ name, children, className = '' }) {
  return (
    <div className={`pv-actor pv-actor--${name} ${className}`} data-actor={name}>
      {children}
    </div>
  )
}

/* ─────────────── Shared scenery ─────────────── */
function Stars({ seed = 1, n = 26 }) {
  const pts = Array.from({ length: n }, (_, i) => {
    const r = Math.sin(i * 12.9898 * seed) * 43758.5453
    const f = r - Math.floor(r)
    return [((i * 61.7 * seed) % 1600), 40 + f * 300, f > 0.8 ? 1.8 : 1.1]
  })
  return (
    <g data-env="stars" fill={B.chalk}>
      {pts.map(([x, y, r], i) => (
        <circle key={i} cx={x} cy={y} r={r} opacity={0.35 + (i % 4) * 0.12} />
      ))}
    </g>
  )
}

function Windows({ x, y, cols, rows, w = 14, h = 18, gx = 12, gy = 14, lit = [], tag }) {
  const cells = []
  for (let r = 0; r < rows; r++) {
    for (let c = 0; c < cols; c++) {
      const i = r * cols + c
      cells.push(
        <rect
          key={i}
          x={x + c * (w + gx)}
          y={y + r * (h + gy)}
          width={w}
          height={h}
          rx="1.5"
          fill={lit.includes(i) ? B.lamp : '#1c2638'}
          data-window={tag ? `${tag}-${i}` : undefined}
          className={lit.includes(i) ? 'is-lit' : ''}
        />,
      )
    }
  }
  return <g>{cells}</g>
}

/* ─────────────── 01 · The street ─────────────── */
export function SceneStreet() {
  return (
    <div className="pv-scene pv-scene--street" data-scene="street">
      <svg className="pv-env" viewBox="0 0 1600 900" preserveAspectRatio="xMidYMax slice" aria-hidden="true">
        <defs>
          <linearGradient id="pv-street-sky" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor="#0f1a33" />
            <stop offset="0.7" stopColor="#24365c" />
            <stop offset="1" stopColor="#3a4d73" />
          </linearGradient>
          <radialGradient id="pv-lamp-pool" cx="50%" cy="0%" r="100%">
            <stop offset="0" stopColor={B.lamp} stopOpacity="0.5" />
            <stop offset="1" stopColor={B.lamp} stopOpacity="0" />
          </radialGradient>
        </defs>
        <rect width="1600" height="900" fill="url(#pv-street-sky)" />
        <Stars seed={1.3} />
        <circle cx="1380" cy="150" r="34" fill={B.chalk} opacity="0.92" />
        <circle cx="1366" cy="142" r="34" fill="#22345a" opacity="0.55" />

        {/* Distant skyline */}
        <g data-env="far" fill="#2a3b5f">
          <rect x="40" y="470" width="120" height="330" />
          <rect x="170" y="410" width="90" height="390" />
          <rect x="1260" y="430" width="110" height="370" />
          <rect x="1390" y="500" width="150" height="300" />
          <rect x="560" y="520" width="80" height="280" />
        </g>

        {/* The tower she stops for */}
        <g data-env="tower">
          <rect x="880" y="190" width="330" height="610" fill="#d9d0c1" />
          <rect x="880" y="190" width="330" height="22" fill="#c4b9a6" />
          <rect x="1180" y="190" width="30" height="610" fill="#bfb3a0" />
          <Windows x={906} y={236} cols={6} rows={14} w={30} h={24} gx={14} gy={16} lit={[3, 8, 14, 15, 21, 26, 33, 40, 44, 51, 57, 62, 69, 75, 80]} tag="t" />
          {/* balconies */}
          {[0, 1, 2, 3, 4, 5, 6].map((i) => (
            <rect key={i} x="872" y={258 + i * 80} width="346" height="6" fill="#bfb3a0" />
          ))}
        </g>

        {/* Ground */}
        <rect x="0" y="780" width="1600" height="120" fill="#121a29" />
        <rect x="0" y="776" width="1600" height="6" fill="#2a3a58" />

        {/* Street lamp and its pool of light */}
        <g data-env="lamp">
          <ellipse cx="330" cy="790" rx="170" ry="26" fill="url(#pv-lamp-pool)" />
          <rect x="326" y="470" width="8" height="310" fill="#0f1625" />
          <path d="M330 470 q0 -30 40 -34" fill="none" stroke="#0f1625" strokeWidth="8" strokeLinecap="round" />
          <path d="M352 432 h38 l-6 14 h-26 z" fill="#0f1625" />
          <ellipse cx="371" cy="448" rx="14" ry="5" fill={B.lampHot} />
          <path className="pv-env-beam" d="M357 450 L300 780 L450 780 L385 450 Z" fill={B.lamp} opacity="0.12" />
        </g>

        {/* For-sale board */}
        <g data-env="sign">
          <rect x="760" y="600" width="8" height="180" fill="#0f1625" />
          <rect x="700" y="540" width="128" height="86" rx="4" fill={B.chalk} />
          <path d="M718 612 V572 A12 12 0 0 1 742 572 V612 Z" fill={B.lamp} />
          <rect x="752" y="566" width="58" height="7" rx="3" fill={B.dusk} />
          <rect x="752" y="582" width="44" height="7" rx="3" fill="#9aa5b4" />
          <rect x="752" y="598" width="52" height="7" rx="3" fill="#9aa5b4" />
        </g>

        {/* Hedge in the foreground */}
        <g data-env="fg" fill="#0b111c">
          <ellipse cx="1480" cy="800" rx="170" ry="60" />
          <ellipse cx="1300" cy="812" rx="120" ry="44" />
          <ellipse cx="60" cy="812" rx="140" ry="46" />
        </g>
      </svg>

      <Actor name="buyer">
        <Buyer />
      </Actor>

      <div className="pv-callcard" data-callcard>
        <span className="pv-callcard__dot" />
        <span className="pv-callcard__label">Calling</span>
        <strong>Agency line</strong>
        <span className="pv-callcard__meta">About the tower on Road 4</span>
      </div>
    </div>
  )
}

/* ─────────────── 02 + 03 · Lumen's room: the call and the brief ─────────────── */
const BRIEF = [
  { key: 'area', icon: 'pin', label: 'Area', value: 'Gachibowli' },
  { key: 'beds', icon: 'beds', label: 'Home', value: '3 bedrooms' },
  { key: 'budget', icon: 'coin', label: 'Budget', value: 'Around ₹1.2 Cr' },
  { key: 'move', icon: 'cal', label: 'Moving', value: 'Within 3 months' },
]


function Glyph({ name }) {
  const s = { fill: 'none', stroke: 'currentColor', strokeWidth: 1.8, strokeLinecap: 'round', strokeLinejoin: 'round' }
  if (name === 'pin') return <svg viewBox="0 0 24 24"><path {...s} d="M12 21s-7-6.5-7-12a7 7 0 0 1 14 0c0 5.5-7 12-7 12Z" /><circle {...s} cx="12" cy="9" r="2.5" /></svg>
  if (name === 'beds') return <svg viewBox="0 0 24 24">{[3, 9.5, 16].map((x) => <path key={x} {...s} d={`M${x} 20v-9a2.5 2.5 0 0 1 5 0v9`} />)}</svg>
  if (name === 'coin') return <svg viewBox="0 0 24 24"><circle {...s} cx="12" cy="12" r="8.5" /><path {...s} d="M9 8h6M9 11h6M10 8c3 0 3 3 0 3l4 5" /></svg>
  return <svg viewBox="0 0 24 24"><rect {...s} x="3.5" y="5" width="17" height="15" rx="2" /><path {...s} d="M3.5 10h17M8 3v4M16 3v4" /></svg>
}

export function SceneRoom() {
  return (
    <div className="pv-scene pv-scene--room" data-scene="room">
      <svg className="pv-env" viewBox="0 0 1600 900" preserveAspectRatio="xMidYMax slice" aria-hidden="true">
        <defs>
          <radialGradient id="pv-room-glow" cx="62%" cy="52%" r="55%">
            <stop offset="0" stopColor="#3b3226" />
            <stop offset="0.55" stopColor="#1a1d27" />
            <stop offset="1" stopColor="#0c1017" />
          </radialGradient>
          <linearGradient id="pv-door-light" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor={B.lampHot} />
            <stop offset="1" stopColor={B.lamp} />
          </linearGradient>
        </defs>
        <rect width="1600" height="900" fill="url(#pv-room-glow)" />
        {/* The great doorway Lumen lives in */}
        <g data-env="door">
          <path d="M840 780 V330 A170 170 0 0 1 1180 330 V780 Z" fill="#20242f" />
          <path d="M870 780 V334 A140 140 0 0 1 1150 334 V780 Z" fill="url(#pv-door-light)" opacity="0.9" />
          <path data-env="door-light" d="M870 780 L700 900 L1320 900 L1150 780 Z" fill={B.lamp} opacity="0.14" />
        </g>
        {/* Floor */}
        <rect x="0" y="780" width="1600" height="120" fill="#10141d" />
        <rect x="0" y="778" width="1600" height="3" fill="#2a2f3c" />
        {/* The connection: a sound wave between Meera and Lumen */}
        <g data-env="wave" fill="none" stroke={B.lamp} strokeLinecap="round">
          <path data-wave="a" strokeWidth="3" d="M470 470 C 540 430, 580 510, 650 470 S 760 430, 830 470" />
          <path data-wave="b" strokeWidth="1.5" opacity="0.5" d="M470 470 C 540 500, 580 440, 650 470 S 760 500, 830 470" />
          <path data-wave-alt="a" d="M470 470 C 540 510, 580 430, 650 470 S 760 510, 830 470" hidden />
          <path data-wave-alt="b" d="M470 470 C 540 440, 580 500, 650 470 S 760 440, 830 470" hidden />
        </g>
      </svg>

      {/* Meera, framed in an arched window: her end of the call */}
      <div className="pv-porthole" data-porthole>
        <div className="pv-porthole__sky" />
        <Actor name="caller">
          <Buyer />
        </Actor>
        <span className="pv-porthole__tag pv-mono">On the line · Meera</span>
      </div>

      <Actor name="agent" className="pv-float">
        <Agent />
      </Actor>

      <span className="pv-connected pv-mono" data-connected>
        <span className="pv-pulse" /> Connected · answered first ring
      </span>

      <Bubble who="buyer" id="hello">Hi, I’m interested in a property I saw.</Bubble>
      <Bubble who="agent" id="welcome">Absolutely! I’d be happy to help. What kind of property are you looking for?</Bubble>
      {QA.map(({ q, a }, i) => (
        <div key={q}>
          <Bubble who="agent" id={`q${i}`}>{q}</Bubble>
          <Bubble who="buyer" id={`a${i}`}>{a}</Bubble>
        </div>
      ))}

      {/* The brief: answers land here as Lumen organises them */}
      <div className="pv-brief" data-brief>
        <div className="pv-brief__head">
          <span className="pv-mono">Buyer brief</span>
          <span className="pv-brief__intent pv-mono">Intent · Buy</span>
        </div>
        <ul>
          {BRIEF.map((row) => (
            <li key={row.key} data-row-brief={row.key}>
              <span className="pv-brief__icon"><Glyph name={row.icon} /></span>
              <span className="pv-brief__label">{row.label}</span>
              <span className="pv-brief__value">{row.value}</span>
              <span className="pv-token" data-token={row.key}>
                <Glyph name={row.icon} />
              </span>
            </li>
          ))}
        </ul>
        <div className="pv-brief__stamp" data-stamp>
          <span className="pv-pulse" /> Priority · Hot
        </div>
      </div>
    </div>
  )
}

/* ─────────────── 04 · The district: discovery ─────────────── */

export function SceneDistrict() {
  return (
    <div className="pv-scene pv-scene--district" data-scene="district">
      <svg className="pv-env" viewBox="0 0 1600 900" preserveAspectRatio="xMidYMax slice" aria-hidden="true">
        <defs>
          <linearGradient id="pv-district-sky" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor="#0c1017" />
            <stop offset="1" stopColor="#1d2943" />
          </linearGradient>
          <linearGradient id="pv-beam" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor={B.lamp} stopOpacity="0.55" />
            <stop offset="1" stopColor={B.lamp} stopOpacity="0" />
          </linearGradient>
        </defs>
        <rect width="1600" height="900" fill="url(#pv-district-sky)" />
        <Stars seed={2.1} n={18} />
        {/* Model base */}
        <path d="M150 700 L1450 700 L1500 760 L100 760 Z" fill="#2a3858" />
        <path d="M100 760 L1500 760 L1500 790 L100 790 Z" fill="#1a2440" />
        {/* Faint street grid on the base */}
        <g stroke="#3a4b70" strokeWidth="1.5">
          {[260, 460, 660, 860, 1060, 1260].map((x) => <path key={x} d={`M${x} 700 L${x - 30} 760`} />)}
          <path d="M140 730 L1470 730" />
        </g>
        {/* Searchlight from Lumen */}
        <path data-beam d="M800 390 L650 700 L950 700 Z" fill="url(#pv-beam)" opacity="0" />
        <g data-blocks>
          {BLOCKS.map((b, i) => (
            <g key={i} data-block={i} data-match={b.match || undefined} className="pv-block">
              <rect x={b.x} y={700 - b.h} width={b.w} height={b.h} fill={b.match ? '#d9d0c1' : '#3a4a6c'} />
              <rect x={b.x + b.w - 10} y={700 - b.h} width="10" height={b.h} fill={b.match ? '#bfb3a0' : '#2e3c5a'} />
              <Windows x={b.x + 10} y={712 - b.h} cols={Math.max(2, Math.floor((b.w - 14) / 22))} rows={Math.floor((b.h - 24) / 30)} w={10} h={14} gx={12} gy={16} lit={b.match ? [0, 2, 3, 5, 6, 8, 9, 11] : [1, 6]} />
              {b.match && (
                <g transform={`translate(${b.x + b.w / 2} ${700 - b.h - 34})`}>
                  {/* Static placement outside, animated pin inside, so GSAP never overwrites the translate */}
                  <g data-pin={b.match}>
                    <path d="M0 26 s-16 -14 -16 -26 a16 16 0 0 1 32 0 c0 12 -16 26 -16 26 z" fill={B.lamp} />
                    <circle cx="0" cy="0" r="6" fill={B.midnight} />
                  </g>
                </g>
              )}
            </g>
          ))}
        </g>
        <g data-env="tag">
          <rect x="1310" y="640" width="150" height="34" rx="17" fill={B.chalk} />
          <text x="1385" y="662" textAnchor="middle" fontFamily="IBM Plex Mono, monospace" fontSize="15" fill={B.midnight}>Gachibowli</text>
        </g>
      </svg>

      <Actor name="scout" className="pv-float">
        <Agent />
      </Actor>

      <div className="pv-brief pv-brief--mini" data-brief-mini>
        <span className="pv-mono">Brief</span>
        <span>Gachibowli · 3 bed · ~₹1.2 Cr · ≤3 mo</span>
      </div>

      <div className="pv-previews" data-previews>
        {['a', 'b', 'c'].map((m, i) => (
          <article key={m} className="pv-preview" data-preview={m}>
            <svg viewBox="0 0 120 70" aria-hidden="true">
              <rect width="120" height="70" fill="#1d2943" />
              <rect x={22 + i * 6} y={18 - i * 4} width={46 + i * 8} height={52 + i * 4} fill="#d9d0c1" />
              <Windows x={28 + i * 6} y={26 - i * 4} cols={3} rows={3} w={7} h={9} gx={6} gy={6} lit={[0, 2, 4, 5, 7]} />
              <rect y="66" width="120" height="4" fill="#2a3858" />
            </svg>
            <span className="pv-preview__tag pv-mono">Illustrative · Option {m.toUpperCase()}</span>
            <strong>3 bedrooms · Gachibowli</strong>
            <span className="pv-preview__fit">{['Within budget', 'Within budget · ready to move', 'Within budget'][i]}</span>
          </article>
        ))}
      </div>

      <div className="pv-porthole pv-porthole--small" data-porthole-small>
        <div className="pv-porthole__sky" />
        <Actor name="viewer">
          <Buyer />
        </Actor>
      </div>
    </div>
  )
}

/* ─────────────── 05 · The doorway: handoff ─────────────── */
export function SceneHandoff() {
  return (
    <div className="pv-scene pv-scene--handoff" data-scene="handoff">
      <svg className="pv-env" viewBox="0 0 1600 900" preserveAspectRatio="xMidYMax slice" aria-hidden="true">
        <defs>
          <linearGradient id="pv-handoff-sky" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor="#101a31" />
            <stop offset="1" stopColor="#2c3e65" />
          </linearGradient>
          <linearGradient id="pv-handoff-door" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor={B.lampHot} />
            <stop offset="1" stopColor={B.lamp} />
          </linearGradient>
        </defs>
        <rect width="1600" height="900" fill="url(#pv-handoff-sky)" />
        <Stars seed={3.7} n={20} />
        {/* The agency: a low stone front with one great lit doorway */}
        <g data-env="agency">
          <rect x="520" y="340" width="560" height="440" fill="#d9d0c1" />
          <rect x="520" y="340" width="560" height="26" fill="#c4b9a6" />
          <path d="M700 780 V520 A100 100 0 0 1 900 520 V780 Z" fill="#20242f" />
          <path data-door d="M722 780 V524 A78 78 0 0 1 878 524 V780 Z" fill="url(#pv-handoff-door)" />
          <Windows x={560} y={400} cols={3} rows={2} w={30} h={46} gx={18} gy={28} lit={[0, 4]} />
          <Windows x={930} y={400} cols={3} rows={2} w={30} h={46} gx={18} gy={28} lit={[1, 3, 5]} />
          <path data-env="door-spill" d="M722 780 L600 900 L1000 900 L878 780 Z" fill={B.lamp} opacity="0.16" />
          {/* The bloom when Lumen returns home */}
          <ellipse data-door-glow cx="800" cy="640" rx="190" ry="220" fill={B.lampHot} opacity="0" />
        </g>
        <rect x="0" y="780" width="1600" height="120" fill="#121a29" />
        <rect x="0" y="776" width="1600" height="6" fill="#2a3a58" />
        {/* Thread of light that joins buyer and consultant */}
        <path data-thread d="M470 560 C 640 420, 960 420, 1130 560" fill="none" stroke={B.lamp} strokeWidth="3" strokeLinecap="round" />
      </svg>

      <Actor name="meera">
        <Buyer />
      </Actor>
      <Actor name="helper" className="pv-float">
        <Agent />
      </Actor>
      <Actor name="consultant" className="pv-actor--mirror">
        <Consultant />
      </Actor>

      <div className="pv-ticket" data-ticket>
        <span className="pv-mono">Lead summary</span>
        <strong>Meera · buying · hot</strong>
        <span>Gachibowli · 3 bed · ~₹1.2 Cr · within 3 months · likes Option B</span>
      </div>

      <div className="pv-visit" data-visit>
        <span className="pv-mono">Site visit booked</span>
        <strong>Saturday · 10:00</strong>
        <span>Added to the agency calendar · SMS confirmation sent</span>
      </div>

      <div className="pv-finale" data-finale>
        <p className="pv-finale__line">
          Every enquiry understood.
          <br />
          <em>Every opportunity moving forward.</em>
        </p>
      </div>
    </div>
  )
}
