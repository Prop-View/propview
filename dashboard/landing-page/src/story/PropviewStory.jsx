import { useGSAP } from '@gsap/react'
import gsap from 'gsap'
import { ScrollToPlugin } from 'gsap/ScrollToPlugin'
import { ScrollTrigger } from 'gsap/ScrollTrigger'
import { useRef } from 'react'
import { QA } from './data'
import { SceneDistrict, SceneHandoff, SceneRoom, SceneStreet } from './scenes'
import { CHAPTERS, districtTimeline, handoffTimeline, roomTimeline, streetTimeline } from './timelines'
import './story.css'

gsap.registerPlugin(ScrollTrigger, ScrollToPlugin)

/*
 * The Propview film: one call, from first ring to front door, told by three
 * characters across four illustrated worlds. Scroll scrubs it (forwards and
 * backwards); Play runs it hands-free; reduced motion gets a storyboard.
 */
export default function PropviewStory() {
  const root = useRef(null)
  const playing = useRef(null)

  useGSAP(
    () => {
      const q = gsap.utils.selector(root)
      const mm = gsap.matchMedia()
      mm.add(
        {
          motion: '(prefers-reduced-motion: no-preference)',
          reduce: '(prefers-reduced-motion: reduce)',
          portrait: '(max-width: 899px), (orientation: portrait) and (max-width: 1100px)',
        },
        (ctx) => {
          const { reduce, portrait } = ctx.conditions
          const [street, room, district, handoff] = ['street', 'room', 'district', 'handoff'].map((s) => q(`[data-scene="${s}"]`)[0])
          const chapterEls = q('[data-chapter]')
          const captionEls = q('[data-caption]')
          const setChapter = (n) => {
            chapterEls.forEach((el, i) => {
              el.classList.toggle('is-on', i === n)
              el.classList.toggle('is-done', i < n)
            })
            captionEls.forEach((el, i) => el.classList.toggle('is-on', i === n))
          }

          if (reduce) {
            // Storyboard: every world at its telling moment, no pinning, no travel.
            root.current.classList.add('pv-story--static')
            ;[streetTimeline(street), roomTimeline(room, { portrait }), districtTimeline(district), handoffTimeline(handoff)].forEach((t) => t.progress(1).pause())
            gsap.set([street, room, district, handoff], { autoAlpha: 1, clipPath: 'none' })
            return () => root.current?.classList.remove('pv-story--static')
          }

          gsap.set([room, district, handoff], { autoAlpha: 0 })
          const s1 = streetTimeline(street)
          const s2 = roomTimeline(room, { portrait })
          const s3 = districtTimeline(district)
          const s4 = handoffTimeline(handoff)

          const master = gsap.timeline({ defaults: { ease: 'none' } })
          master.addLabel('c0', 0).add(s1, 0)

          // 1 → 2: the call card opens into Lumen's room through a circular aperture.
          const t1 = s1.duration() - 0.3
          master
            .to(q('[data-callcard]'), { scale: 3.2, autoAlpha: 0, duration: 0.7, ease: 'power2.in' }, t1)
            .set(room, { autoAlpha: 1 }, t1 + 0.2)
            .fromTo(room, { clipPath: 'circle(0% at 50% 52%)' }, { clipPath: 'circle(75% at 50% 52%)', duration: 0.9, ease: 'power2.inOut' }, t1 + 0.2)
            .set(street, { autoAlpha: 0 }, t1 + 1.1)
            .addLabel('c1', t1 + 0.4)
            .add(s2, t1 + 0.5)
          master.addLabel('c2', t1 + 0.5 + s2.labels.brief)

          // 2 → 3: we pull back from the room and drop into the model of the district.
          const t2 = t1 + 0.5 + s2.duration()
          master
            .to(room, { scale: 0.86, autoAlpha: 0, duration: 0.8, ease: 'power2.in' }, t2)
            .fromTo(district, { autoAlpha: 0, scale: 1.18 }, { autoAlpha: 1, scale: 1, duration: 1, ease: 'power2.out' }, t2 + 0.3)
            .addLabel('c3', t2 + 0.3)
            .add(s3, t2 + 0.6)

          // 3 → 4: a door-shaped wipe carries us to the agency.
          const t3 = t2 + 0.6 + s3.duration()
          master
            .set(handoff, { autoAlpha: 1 }, t3)
            .fromTo(handoff, { clipPath: 'inset(0% 0% 0% 100%)' }, { clipPath: 'inset(0% 0% 0% 0%)', duration: 0.9, ease: 'power3.inOut' }, t3)
            .set(district, { autoAlpha: 0 }, t3 + 0.9)
            .addLabel('c4', t3)
            .add(s4, t3 + 0.6)

          const starts = [0, 1, 2, 3, 4].map((i) => master.labels[`c${i}`])
          const st = ScrollTrigger.create({
            trigger: root.current,
            start: 'top top',
            end: () => `+=${(portrait ? 5.2 : 6) * window.innerHeight}`,
            pin: q('[data-story-pin]')[0],
            scrub: 0.7,
            animation: master,
            invalidateOnRefresh: true,
            // Created before the page's earlier pins (child effects run first), so it must
            // re-measure after them or its start ignores their pin spacing.
            refreshPriority: -1,
            onUpdate: (self) => {
              const t = self.progress * master.duration()
              let n = 0
              starts.forEach((s, i) => { if (t >= s - 0.01) n = i })
              setChapter(n)
              q('[data-story-bar]')[0].style.transform = `scaleX(${self.progress})`
              root.current.classList.toggle('is-ended', self.progress > 0.96)
            },
          })
          setChapter(0)
          ScrollTrigger.sort()
          requestAnimationFrame(() => ScrollTrigger.refresh())

          // Play: scroll through the film hands-free; any user scroll takes back control.
          const play = (fromStart) => {
            playing.current?.kill()
            const startY = st.start + 1
            const remaining = fromStart ? 1 : 1 - st.progress
            if (fromStart) window.scrollTo(0, startY)
            playing.current = gsap.to(window, {
              scrollTo: { y: st.end - 2, autoKill: true },
              duration: Math.max(4, 30 * remaining),
              ease: 'none',
            })
          }
          const onPlay = () => play(st.progress > 0.98)
          const onReplay = () => play(true)
          const jump = (i) => window.scrollTo({ top: st.start + (starts[i] / master.duration()) * (st.end - st.start) + 2, behavior: 'smooth' })
          const playBtn = q('[data-story-play]')[0]
          const replayBtn = q('[data-story-replay]')[0]
          playBtn.addEventListener('click', onPlay)
          replayBtn.addEventListener('click', onReplay)
          const chapterHandlers = chapterEls.map((el, i) => {
            const h = () => jump(i)
            el.addEventListener('click', h)
            return h
          })

          return () => {
            playing.current?.kill()
            playBtn.removeEventListener('click', onPlay)
            replayBtn.removeEventListener('click', onReplay)
            chapterEls.forEach((el, i) => el.removeEventListener('click', chapterHandlers[i]))
          }
        },
      )
      return () => mm.revert()
    },
    { scope: root },
  )

  return (
    <section className="pv-story" ref={root} aria-labelledby="pv-story-title" id="film">
      <div className="pv-story__pin" data-story-pin>
        <header className="pv-story__bar">
          <div className="pv-story__head">
            <p className="pv-index"><span className="pv-mono">05</span> First ring to front door</p>
            <h2 id="pv-story-title" className="pv-story__title">One call, <em>start to finish.</em></h2>
          </div>
          <div className="pv-story__captions" aria-live="polite">
            {CHAPTERS.map((c, i) => (
              <p key={c.id} className="pv-story__caption" data-caption={i}>
                <span className="pv-mono">{String(i + 1).padStart(2, '0')} · {c.label}</span>
                {c.title}
              </p>
            ))}
          </div>
        </header>

        <div className="pv-story__frame" data-story-frame>
          <SceneStreet />
          <SceneRoom />
          <SceneDistrict />
          <SceneHandoff />
          <p className="pv-story__note pv-mono">Illustrative demonstration · people, places and listings are examples</p>
          <button type="button" className="pv-story__replay" data-story-replay>
            <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><path d="M3 8a5 5 0 1 0 1.5-3.5M3 2.5V5h2.5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" /></svg>
            Watch again
          </button>
        </div>

        <footer className="pv-story__rail">
          <button type="button" className="pv-story__play" data-story-play>
            <svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true"><path d="M4 2.5v11l9-5.5z" fill="currentColor" /></svg>
            Play the film
          </button>
          <ol className="pv-story__chapters" aria-label="Chapters">
            {CHAPTERS.map((c, i) => (
              <li key={c.id}>
                <button type="button" data-chapter={i}>
                  <span className="pv-mono">{String(i + 1).padStart(2, '0')}</span> {c.label}
                </button>
              </li>
            ))}
          </ol>
          <div className="pv-story__progress" aria-hidden="true"><span data-story-bar /></div>
        </footer>
      </div>

      <details className="pv-story__transcript">
        <summary>Read the call</summary>
        <ol>
          <li><b>Meera:</b> Hi, I’m interested in a property I saw.</li>
          <li><b>Propview:</b> Absolutely! I’d be happy to help. What kind of property are you looking for?</li>
          {QA.flatMap(({ q, a }) => [
            <li key={q}><b>Propview:</b> {q}</li>,
            <li key={a}><b>Meera:</b> {a}</li>,
          ])}
          <li>Propview records the brief (Gachibowli, 3 bedrooms, around ₹1.2 crore, within 3 months), scores the lead and searches the agency’s listings.</li>
          <li>Meera likes one option. Propview hands a lead summary to the consultant and books a site visit, confirmed by SMS.</li>
        </ol>
      </details>
    </section>
  )
}
