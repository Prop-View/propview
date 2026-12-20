import { useRef, useState } from 'react'
import { preload } from 'react-dom'
import { Link } from 'react-router-dom'
import { shouldPlaySplash } from './introState'
import Splash from './Splash'
import PropviewStory from './story/PropviewStory'
import useLandingMotion from './useLandingMotion'
import './landing.css'

// "Book a demo" needs a real destination. Set VITE_DEMO_URL (a calendar link,
// a form) once one exists; until then it falls back to self-serve signup.
const DEMO_URL = import.meta.env.VITE_DEMO_URL || '/signup'
const YEAR = new Date().getFullYear()

// Widths actually written by landing-page/scripts/generate-landing-images.py.
const WIDE = [640, 1024, 1536]
const TALL = [640, 896]
const TALL_SET = new Set(['facade', 'balconies', 'bedroom'])

function srcSet(name) {
  const widths = TALL_SET.has(name) ? TALL : WIDE
  return widths
    .map((w, i) => {
      const file = i === widths.length - 1 ? name : `${name}-${w === 640 ? 'sm' : 'md'}`
      return `/landing/${file}.webp ${w}w`
    })
    .join(', ')
}

function Img({ name, alt, sizes = '100vw', eager = false, className = '', ...rest }) {
  return (
    <img
      src={`/landing/${name}.webp`}
      srcSet={srcSet(name)}
      sizes={sizes}
      alt={alt}
      loading={eager ? 'eager' : 'lazy'}
      fetchPriority={eager ? 'high' : undefined}
      decoding="async"
      className={className}
      {...rest}
    />
  )
}

function DemoLink({ className, children }) {
  const external = /^https?:/.test(DEMO_URL)
  const content = (
    <>
      <span>{children}</span>
      <span className="pv-btn__chip" aria-hidden="true">
        <Arrow />
      </span>
    </>
  )
  return external ? (
    <a href={DEMO_URL} className={className} target="_blank" rel="noreferrer">
      {content}
    </a>
  ) : (
    <Link viewTransition to={DEMO_URL} className={className}>
      {content}
    </Link>
  )
}

function Arrow() {
  return (
    <svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.5">
      <path d="M3 13 13 3M5.5 3H13v7.5" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  )
}

/* The mark: a doorway with its light on. */
function Mark({ size = 22 }) {
  return (
    <svg viewBox="0 0 24 24" width={size} height={size} aria-hidden="true" className="pv-mark">
      <path d="M5 21V10a7 7 0 0 1 14 0v11" fill="none" stroke="currentColor" strokeWidth="1.5" />
      <path d="M9.5 21v-6.5a2.5 2.5 0 0 1 5 0V21Z" className="pv-mark__light" />
    </svg>
  )
}

function Lines({ lines }) {
  return lines.map((line, i) => (
    <span key={i} className="pv-line">
      <span className="pv-line__inner">{line}</span>
    </span>
  ))
}

const CAPABILITIES = [
  ['Ask the way you’d ask a friend', 'No forms, no filters, no portal. A buyer calls and describes the home they want, at any hour, and a calm, natural voice picks up on the first ring.'],
  ['Understands what they mean', 'Area, type of home, bedrooms, budget, how soon. Picked up from ordinary conversation, one question at a time, never a questionnaire.'],
  ['Finds the homes that fit', 'Searches your listings while the buyer is still talking and narrows them to the few that match. It only ever describes what is really there.'],
  ['Books the viewing on the spot', 'Offers open times from your connected calendar and confirms the booking by SMS, once those integrations are switched on.'],
  ['Sends you buyers who are ready', 'Records intent, budget, timeline and who makes the decision, then scores the lead so your team calls the serious ones first.'],
  ['A person when it matters', 'When a buyer needs a human, the call goes to your agent with a summary of everything said so far.'],
]

// An illustrative enquiry. Each highlighted phrase maps to a field Propview really records.
const ENQUIRY = [
  { said: ['We’re looking to ', 'buy', ', ideally a ', 'three-bedroom house', '.'], fields: [['Intent', 'Buy'], ['Property', 'House · 3 bed']] },
  { said: ['Somewhere ', 'in the city', ' if we can.'], fields: [['Location', 'City']] },
  { said: ['We’re ', 'pre-approved', ', so we know our ceiling.'], fields: [['Budget', 'Ceiling recorded']] },
  { said: ['Hoping to move ', 'before spring', '. It’s ', 'the two of us deciding', '.'], fields: [['Timeline', 'Within 3 months'], ['Decision', 'Joint']] },
]

const GALLERY = [
  ['living', 'The room they picture first', 'Living'],
  ['kitchen', 'Where the evening happens', 'Kitchen'],
  ['bedroom', 'Somewhere quiet', 'Bedroom'],
  ['courtyard', 'A little sky of their own', 'Outdoors'],
  ['facade', 'The view from the street', 'Façade'],
]


const OUTCOMES = [
  ['Search without the slog', 'Buyers skip the scrolling and the filters, and hear the homes that fit in a single call.'],
  ['No buyer left waiting', 'The call that lands mid-viewing or after dark still ends with a real shortlist.'],
  ['Buyers who arrive ready', 'Every enquiry comes with the same structured brief and a score, so priorities are obvious.'],
  ['Follow-up that follows up', 'Missed viewings and buyers who didn’t book can be re-contacted by SMS automatically.'],
]

// Only what is built and tested. No latency figures: the measured numbers
// don't yet meet the plan's targets (see services/vap-sidecar/README.md and
// tests/integration/README.md), so the page doesn't quote any.
const TECH = [
  ['Native speech-to-speech', 'One model hears the caller and speaks the reply. There is no transcribe-then-read relay in between, so tone, pace and hesitation carry through.'],
  ['Full duplex', 'It listens while it talks. A caller can cut in at any moment and it stops, the way a person would, and the record keeps only what was actually said.'],
  ['Predictive turn-taking', 'A speech detector running alongside the call notices the caller starting to talk before the model does, and clears the reply already queued.'],
  ['No dead air', 'When a lookup runs past half a second, it says “let me check that” in the same voice, then gives the answer.'],
  ['Grounded in your data', 'Every listing, open slot and booking comes from a live database query made during the call, never from the model’s imagination.'],
  ['English and Arabic', 'Built for both languages, following whichever one the caller is speaking, with a choice of 30 voices.'],
  ['A backup voice stack', 'If the primary model slows down or drops, the call is built to switch to a separate speech pipeline instead of ending.'],
  ['Private by design', 'Each agency’s data is walled off at the database level, and personal details are masked before a conversation is stored.'],
]

const LOG = [
  ['Mon', '200 listings scrolled', 'No fit'],
  ['Wed', 'Enquiry form sent', 'No reply'],
  ['Fri', 'Callback promised', 'Missed'],
]

export default function Landing() {
  const root = useRef(null)
  const [menuOpen, setMenuOpen] = useState(false)
  // Decided once per mount: first visit in a session, motion allowed.
  const [withIntro] = useState(shouldPlaySplash)
  const [introDone, setIntroDone] = useState(!withIntro)
  preload('/landing/hero.webp', { as: 'image', imageSrcSet: srcSet('hero'), imageSizes: '100vw', fetchPriority: 'high' })
  if (withIntro) preload('/landing/splash.webp', { as: 'image', fetchPriority: 'high' })
  useLandingMotion(root, { afterIntro: withIntro })

  function handleIntroDone() {
    setIntroDone(true)
    window.dispatchEvent(new Event('pv:intro-done'))
  }

  return (
    <div className="pv" ref={root}>
      {!introDone && <Splash heroSrc="/landing/hero.webp" onDone={handleIntroDone} />}
      <a href="#main" className="pv-skip">Skip to content</a>

      {/* ───────────────────────── Navigation ───────────────────────── */}
      <header className="pv-nav" data-nav>
        <nav className="pv-nav__inner" aria-label="Primary">
          <ul className="pv-nav__links pv-nav__links--left">
            <li><a href="#method" className="pv-link">Method</a></li>
            <li><a href="#platform" className="pv-link">Platform</a></li>
            <li><a href="#outcomes" className="pv-link">Outcomes</a></li>
          </ul>
          <a href="#top" className="pv-wordmark" aria-label="Propview, back to top">
            <Mark />
            <span>Propview</span>
          </a>
          <ul className="pv-nav__links pv-nav__links--right">
            <li><Link viewTransition to="/login" className="pv-link">Sign in</Link></li>
            <li><DemoLink className="pv-btn pv-btn--lamp pv-btn--sm">Book a demo</DemoLink></li>
          </ul>
          <button
            type="button"
            className="pv-burger"
            aria-expanded={menuOpen}
            aria-controls="pv-menu"
            aria-label={menuOpen ? 'Close menu' : 'Open menu'}
            onClick={() => setMenuOpen((v) => !v)}
          >
            <span /><span />
          </button>
        </nav>
        <div id="pv-menu" className={`pv-menu ${menuOpen ? 'is-open' : ''}`} hidden={!menuOpen}>
          {[['#method', 'Method'], ['#platform', 'Platform'], ['#outcomes', 'Outcomes']].map(([href, label], i) => (
            <a key={href} href={href} onClick={() => setMenuOpen(false)} style={{ '--i': i }}>
              {label}
            </a>
          ))}
          <Link viewTransition to="/login" style={{ '--i': 3 }}>Sign in</Link>
          <DemoLink className="pv-btn pv-btn--lamp">Book a demo</DemoLink>
        </div>
      </header>

      <main id="main">
        {/* ───────────────────────── 1 · Hero ───────────────────────── */}
        <section className="pv-hero" id="top" data-hero>
          <div className="pv-hero__frame" data-hero-frame>
            <div className="pv-hero__reveal" data-hero-reveal>
              <div className="pv-hero__zoom" data-hero-zoom>
                <Img name="hero" eager alt="A long, low stone house on a hillside at dusk, every window lit" className="pv-hero__img" data-hero-img />
              </div>
              <div className="pv-hero__shade" aria-hidden="true" />
            </div>
          </div>
          <div className="pv-hero__content" data-hero-content>
            <div className="pv-hero__meta" data-rise>
              <span>Property search, by conversation</span>
            </div>
            <h1 className="pv-hero__title" data-hero-title>
              <Lines lines={['Find a home.']} />
              <span className="pv-line"><span className="pv-line__inner"><em>Just ask.</em></span></span>
            </h1>
            <div className="pv-hero__aside">
              <p data-rise>
                No portals, no filters, no waiting for a callback. A buyer describes the home they want in their own
                words, and Propview finds the listings that fit while they’re still on the line, then books the viewing.
              </p>
              <div className="pv-hero__ctas" data-rise>
                <DemoLink className="pv-btn pv-btn--lamp">Book a demo</DemoLink>
                <a href="#problem" className="pv-btn pv-btn--ghost">See how it works</a>
              </div>
            </div>
            <a href="#problem" className="pv-scrollcue" data-rise aria-label="Scroll to the next section">
              <span className="pv-scrollcue__line" aria-hidden="true" />
            </a>
          </div>
        </section>

        {/* ───────────────────────── 2 · The problem ───────────────────────── */}
        <section className="pv-section pv-problem" id="problem">
          <div className="pv-split">
            <div className="pv-split__text">
              <p className="pv-index" data-reveal>The search today</p>
              <h2 className="pv-h2" data-split>
                Looking for a home is <em>exhausting.</em>
              </h2>
              <p className="pv-body" data-reveal>
                Endless scrolling, filters that never quite fit, enquiries that sit unanswered for days. Buyers know
                exactly what they want. They just can’t find anyone to ask.
              </p>
              <ol className="pv-log" data-reveal aria-label="A week of searching">
                {LOG.map(([time, where, status]) => (
                  <li key={time}>
                    <span className="pv-meta">{time}</span>
                    <span>{where}</span>
                    <span className="pv-meta pv-log__status">{status}</span>
                  </li>
                ))}
              </ol>
            </div>
            <figure className="pv-split__media">
              <div className="pv-frame pv-frame--tall" data-clip>
                <Img name="problem" sizes="(min-width: 900px) 55vw, 100vw" alt="An agency office at night, empty except for a desk lamp left on beside the phone" data-parallax />
              </div>
            </figure>
          </div>
        </section>

        {/* ───────────────────────── 3 · Introducing ───────────────────────── */}
        <section className="pv-section pv-intro pv-dusk" id="method">
          <p className="pv-index pv-center" data-reveal>Introducing Propview</p>
          <h2 className="pv-display pv-center" data-split>
            Describe the home. <em>We’ll find it.</em>
          </h2>
          <p className="pv-manifesto" data-manifesto>
            Propview turns a phone call into a property search. A buyer says what they want in plain words and
            hears back the homes that actually fit, from the listings your agency really has, in seconds, not days.
          </p>

          <div className="pv-capabilities">
            <div className="pv-capabilities__media">
              <div className="pv-frame pv-frame--sticky" data-clip>
                <Img name="balconies" sizes="(min-width: 900px) 40vw, 100vw" alt="A residential tower at dusk, scattered windows glowing" data-parallax />
              </div>
            </div>
            <ol className="pv-capabilities__list">
              {CAPABILITIES.map(([title, text], i) => (
                <li key={title} className="pv-cap" data-row>
                  <span className="pv-cap__num pv-meta">{String(i + 1).padStart(2, '0')}</span>
                  <h3 className="pv-cap__title">{title}</h3>
                  <p className="pv-cap__text">{text}</p>
                </li>
              ))}
            </ol>
          </div>
        </section>

        {/* ───────────────────────── 4 · Intelligence ───────────────────────── */}
        <section className="pv-intel pv-dusk" id="platform" data-intel>
          <div className="pv-intel__stage">
            <div className="pv-intel__head">
              <p className="pv-index">Listening</p>
              <h2 className="pv-h2">
                It hears what they want <em>without a single form.</em>
              </h2>
            </div>
            <div className="pv-intel__grid">
              <div className="pv-intel__media">
                <div className="pv-frame">
                  <Img name="voice" sizes="(min-width: 900px) 34vw, 100vw" alt="Ripples of warm light and blue shadow across a curved plaster wall, like sound" data-parallax />
                </div>
              </div>
              <div className="pv-intel__talk" aria-label="An illustrative enquiry">
                <p className="pv-tag pv-meta">An example call</p>
                {ENQUIRY.map((line, i) => (
                  <p key={i} className="pv-said" data-said={i}>
                    {line.said.map((part, j) =>
                      j % 2 === 1 ? <mark key={j}>{part}</mark> : <span key={j}>{part}</span>,
                    )}
                  </p>
                ))}
              </div>
              <div className="pv-intel__record">
                <div className="pv-record">
                  <div className="pv-record__head">
                    <span className="pv-meta">Lead record</span>
                  </div>
                  <dl>
                    {ENQUIRY.flatMap((line, i) =>
                      line.fields.map(([k, v]) => (
                        <div key={k} className="pv-field" data-field={i}>
                          <dt>{k}</dt>
                          <dd>{v}</dd>
                        </div>
                      )),
                    )}
                  </dl>
                  <div className="pv-record__foot" data-field={ENQUIRY.length - 1}>
                    <span>Priority</span>
                    <span>Scored on hang-up</span>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* ───────────────────────── 5 · Property discovery ───────────────────────── */}
        <section className="pv-discovery" data-discovery>
          <div className="pv-discovery__stage">
            <div className="pv-discovery__window" data-window>
              <Img name="discovery" sizes="100vw" alt="A timber and glass villa glowing at dusk, reflected in still water" data-window-img />
              <div className="pv-discovery__shade" aria-hidden="true" data-window-shade />
            </div>
            <div className="pv-discovery__text">
              <p className="pv-index pv-index--center" data-window-label>Discovery</p>
              <h2 className="pv-display" data-window-title>
                The right homes, <em>found mid-sentence.</em>
              </h2>
              <p className="pv-discovery__sub" data-window-sub>
                Matched by area, type, bedrooms, bathrooms and price across the inventory you manage, so buyers hear
                the few that fit instead of scrolling past hundreds. Nothing invented, nothing embellished.
              </p>
            </div>
          </div>
        </section>

        <section className="pv-gallery" data-gallery aria-label="Rooms buyers ask about">
          <div className="pv-gallery__pin">
            <div className="pv-gallery__head">
              <p className="pv-index">Rooms buyers ask about</p>
              <p className="pv-gallery__note">Photography is illustrative. On a call, Propview describes only the listings you have imported.</p>
            </div>
            <div className="pv-gallery__track" data-track>
              {GALLERY.map(([name, title, label], i) => (
                <figure key={name} className={`pv-tile ${TALL_SET.has(name) ? 'pv-tile--tall' : ''}`}>
                  <div className="pv-tile__img">
                    <Img name={name} sizes="(min-width: 900px) 40vw, 80vw" alt={title} />
                  </div>
                  <figcaption>
                    <span className="pv-tile__num pv-meta">{String(i + 1).padStart(2, '0')}</span>
                    <span className="pv-tile__title">{title}</span>
                    <span className="pv-tile__label pv-meta">{label}</span>
                  </figcaption>
                </figure>
              ))}
            </div>
            <div className="pv-gallery__progress" aria-hidden="true"><span data-gallery-bar /></div>
          </div>
        </section>

        {/* ───────────────────────── 6 · The film ───────────────────────── */}
        <PropviewStory />

        {/* ───────────────────────── 7 · Technology ───────────────────────── */}
        <section className="pv-section pv-tech pv-dusk" id="technology">
          <div className="pv-product__head">
            <p className="pv-index" data-reveal>Under the hood</p>
            <h2 className="pv-display" data-split>
              Speech in, speech out. <em>Nothing lost between.</em>
            </h2>
            <p className="pv-body" data-reveal>
              Most voice bots turn the caller into text, think in text, then read a reply aloud. Propview runs on a
              native speech-to-speech model: it hears a voice and answers in one, in a single step.
            </p>
          </div>
          <div className="pv-tech__grid">
            {TECH.map(([t, d]) => (
              <div key={t} className="pv-note" data-row>
                <h3>{t}</h3>
                <p>{d}</p>
              </div>
            ))}
          </div>
        </section>

        {/* ───────────────────────── 8 · Dashboard ───────────────────────── */}
        <section className="pv-section pv-product" data-product>
          <div className="pv-product__head">
            <p className="pv-index" data-reveal>The dashboard</p>
            <h2 className="pv-display" data-split>
              Every call, <em>on the record.</em>
            </h2>
            <p className="pv-body" data-reveal>
              Every search a buyer makes by voice lands in your dashboard: what they asked for, the homes they heard,
              the viewing they booked. Transcribed, scored and ready for the agent who picks it up.
            </p>
          </div>
          <div className="pv-product__stage">
            <figure className="pv-screen pv-screen--main" data-screen>
              <img src="/landing/app-dashboard.webp" alt="The Propview dashboard: calls today, average duration, conversion, hot leads, call volume, lead priority and recent calls" loading="lazy" decoding="async" />
            </figure>
            <figure className="pv-screen pv-screen--detail" data-screen-detail>
              <img src="/landing/app-call.webp" alt="A call detail view with the outcome, duration, the tools Propview used and the full transcript" loading="lazy" decoding="async" />
            </figure>
          </div>
          <div className="pv-product__notes">
            {[
              ['The log', 'Every call, its length and how it ended.'],
              ['The transcript', 'The whole conversation, turn by turn, with each tool Propview reached for.'],
              ['The score', 'Hot, warm or cool, drawn from the qualification details.'],
              ['The diary', 'Viewings booked on calls, sitting beside your listings.'],
            ].map(([t, d]) => (
              <div key={t} className="pv-note" data-row>
                <h3>{t}</h3>
                <p>{d}</p>
              </div>
            ))}
          </div>
          <p className="pv-fineprint pv-meta">Screens from the Propview application, shown with sample data.</p>
        </section>

        {/* ───────────────────────── 8 · Outcome ───────────────────────── */}
        <section className="pv-section pv-outcome pv-dusk" id="outcomes">
          <div className="pv-outcome__grid">
            <div className="pv-outcome__head">
              <p className="pv-index" data-reveal>What changes</p>
              <h2 className="pv-h2" data-split>
                Easier for buyers. <em>Faster for you.</em>
              </h2>
              <div className="pv-frame pv-frame--portrait" data-clip>
                <Img name="facade" sizes="(min-width: 900px) 30vw, 100vw" alt="An apartment façade at dusk, some windows lit and some dark" data-parallax />
              </div>
            </div>
            <ol className="pv-outcome__list">
              {OUTCOMES.map(([t, d], i) => (
                <li key={t} className="pv-out" data-row>
                  <span className="pv-out__num">{['i', 'ii', 'iii', 'iv'][i]}</span>
                  <h3>{t}</h3>
                  <p>{d}</p>
                </li>
              ))}
            </ol>
          </div>
          <p className="pv-fineprint">
            A Fair Housing guardrail screens caller requests and redirects discriminatory ones. It supports your
            compliance process; it doesn’t replace it.
          </p>
        </section>

        {/* ───────────────────────── 9 · Final CTA ───────────────────────── */}
        <section className="pv-cta" data-cta>
          <div className="pv-cta__frame" data-cta-frame>
            <Img name="cta" sizes="100vw" alt="A hillside home at night, its interiors glowing beneath a sky of stars" data-cta-img />
            <div className="pv-cta__shade" aria-hidden="true" />
          </div>
          <div className="pv-cta__content">
            <p className="pv-index" data-reveal>Get started</p>
            <h2 className="pv-display pv-cta__title" data-split>
              Finding a home, <em>made easy.</em>
            </h2>
            <p data-reveal>Give your buyers the simplest way to find their next home: just ask. We’ll let you hear it for yourself.</p>
            <div className="pv-hero__ctas" data-reveal>
              <DemoLink className="pv-btn pv-btn--lamp">Book a demo</DemoLink>
              <Link viewTransition to="/signup" className="pv-btn pv-btn--ghost">Talk to us</Link>
            </div>
          </div>
        </section>
      </main>

      <footer className="pv-footer">
        <div className="pv-footer__grid">
          <div className="pv-footer__brand">
            <span className="pv-wordmark pv-wordmark--footer"><Mark size={28} /><span>Propview</span></span>
            <p>Finding a home, as easy as asking.</p>
          </div>
          <div>
            <h4 className="pv-meta">Explore</h4>
            <a href="#method">Method</a>
            <a href="#platform">Platform</a>
            <a href="#technology">Technology</a>
            <a href="#outcomes">Outcomes</a>
          </div>
          <div>
            <h4 className="pv-meta">Agencies</h4>
            <Link viewTransition to="/login">Sign in</Link>
            <Link viewTransition to="/signup">Open an account</Link>
            <DemoLink className="pv-footer__demo">Book a demo</DemoLink>
          </div>
          <div>
            <h4 className="pv-meta">A note</h4>
            <p>The photography on this page is AI-generated and illustrative. It does not show listed properties.</p>
          </div>
        </div>
        <div className="pv-footer__base pv-meta">
          <span>© {YEAR} Propview</span>
          <a href="#top" className="pv-link">Back to the top ↑</a>
        </div>
        <p className="pv-footer__mega" aria-hidden="true">Find a home. <em>Just ask.</em></p>
      </footer>
    </div>
  )
}
