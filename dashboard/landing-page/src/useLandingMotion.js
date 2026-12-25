import { useGSAP } from '@gsap/react'
import gsap from 'gsap'
import { ScrollTrigger } from 'gsap/ScrollTrigger'

gsap.registerPlugin(useGSAP, ScrollTrigger)

const EASE = 'expo.out'

/* Wrap each word of an element in spans so it can be masked or filled. Idempotent. */
function splitWords(el, cls) {
  if (el.dataset.splitDone) return [...el.querySelectorAll(`.${cls}`)]
  const words = []
  const walk = (node) => {
    ;[...node.childNodes].forEach((child) => {
      if (child.nodeType === Node.TEXT_NODE) {
        const frag = document.createDocumentFragment()
        child.textContent.split(/(\s+)/).forEach((part) => {
          if (!part) return
          if (/^\s+$/.test(part)) {
            frag.append(part)
            return
          }
          const outer = document.createElement('span')
          outer.className = cls
          const inner = document.createElement('span')
          inner.textContent = part
          outer.append(inner)
          frag.append(outer)
          words.push(outer)
        })
        child.replaceWith(frag)
      } else if (child.nodeType === Node.ELEMENT_NODE) {
        walk(child)
      }
    })
  }
  walk(el)
  el.dataset.splitDone = '1'
  return words
}

export default function useLandingMotion(scope, { afterIntro = false } = {}) {
  useGSAP(
    () => {
      const q = gsap.utils.selector(scope)
      const nav = q('[data-nav]')[0]

      // Nav: transparent over the hero, solid after; hides on scroll down, returns on scroll up.
      ScrollTrigger.create({
        start: () => window.innerHeight * 0.85,
        end: 'max',
        onToggle: (self) => nav?.classList.toggle('is-solid', self.isActive),
        onUpdate: (self) => {
          if (!nav || nav.querySelector('.pv-menu.is-open')) return
          nav.classList.toggle('is-hidden', self.direction === 1 && self.scroll() > window.innerHeight * 1.4)
        },
      })

      const mm = gsap.matchMedia()
      mm.add(
        {
          motion: '(prefers-reduced-motion: no-preference)',
          desktop: '(min-width: 900px)',
        },
        (ctx) => {
          const { motion, desktop } = ctx.conditions
          if (!motion) return // Reduced motion: CSS rest states are the final states.

          /* ── 1 · Hero entrance ── */
          // After the intro, the splash has already revealed the image in this exact frame,
          // so only the type enters. Without it, the frame wipes up on its own.
          const intro = gsap.timeline({ defaults: { ease: EASE }, paused: afterIntro })
          const playIntro = () => intro.play()
          if (!afterIntro) {
            intro
              .fromTo('[data-hero-reveal]', { clipPath: 'inset(100% 0% 0% 0%)' }, { clipPath: 'inset(0% 0% 0% 0%)', duration: 1.6, ease: 'expo.inOut' })
              .from('[data-hero-img]', { scale: 1.3, duration: 2.6 }, '<0.2')
          }
          intro
            .from('[data-hero-title] .pv-line__inner', { yPercent: 110, duration: 1.2, stagger: 0.1 }, afterIntro ? 0 : '-=1.9')
            .from('[data-hero] [data-rise]', { y: 24, opacity: 0, duration: 1, stagger: 0.08 }, afterIntro ? 0.25 : '-=1.1')
            .from(nav, { opacity: 0, duration: 1 }, '<')
          if (afterIntro) {
            intro.progress(0) // render start states now, under the splash
            window.addEventListener('pv:intro-done', playIntro, { once: true })
          }

          /* ── 1 · Hero exit: the frame closes in like an aperture, the type drifts up ── */
          gsap.timeline({
            scrollTrigger: { trigger: '[data-hero]', start: 'top top', end: 'bottom top', scrub: 0.6 },
          })
            .fromTo('[data-hero-frame]', { clipPath: 'inset(0% 0% 0% 0% round 6px)' }, { clipPath: 'inset(0% 3% 14% 3% round 20px)', ease: 'none' }, 0)
            .fromTo('[data-hero-zoom]', { scale: 1, yPercent: 0 }, { scale: 1.14, yPercent: 7, ease: 'none' }, 0)
            .fromTo('[data-hero-content]', { yPercent: 0, opacity: 1 }, { yPercent: -16, opacity: 0, ease: 'none' }, 0)

          /* ── Headlines: masked word rise ── */
          q('[data-split]').forEach((el) => {
            const words = splitWords(el, 'pv-w')
            gsap.from(
              words.map((w) => w.firstChild),
              {
                yPercent: 110,
                duration: 1.1,
                ease: EASE,
                stagger: 0.045,
                scrollTrigger: { trigger: el, start: 'top 85%', once: true },
              },
            )
          })

          /* ── Generic reveals ── */
          ScrollTrigger.batch(q('[data-reveal], [data-row]'), {
            start: 'top 88%',
            once: true,
            onEnter: (els) =>
              gsap.from(els, { y: 32, opacity: 0, duration: 1, ease: EASE, stagger: 0.08, overwrite: true }),
          })

          /* ── Image frames: clip reveal from the bottom + inner parallax ── */
          q('[data-clip]').forEach((frame) => {
            gsap.from(frame, {
              clipPath: 'inset(100% 0% 0% 0%)',
              duration: 1.6,
              ease: 'expo.inOut',
              scrollTrigger: { trigger: frame, start: 'top 82%', once: true },
            })
          })
          q('[data-parallax]').forEach((img) => {
            gsap.fromTo(
              img,
              { yPercent: -6 },
              { yPercent: 6, ease: 'none', scrollTrigger: { trigger: img.parentElement, start: 'top bottom', end: 'bottom top', scrub: true } },
            )
          })

          /* ── 3 · Manifesto: words light up from faint to chalk at reading pace ── */
          const manifesto = q('[data-manifesto]')[0]
          if (manifesto) {
            const words = splitWords(manifesto, 'pv-word')
            gsap.fromTo(
              words,
              { color: 'rgba(238, 234, 227, 0.16)' },
              {
                color: '#eeeae3',
                ease: 'none',
                stagger: 0.1,
                scrollTrigger: { trigger: manifesto, start: 'top 78%', end: 'bottom 42%', scrub: true },
              },
            )
          }

          /* ── 4 · Intelligence: pinned, each spoken line fills its fields ── */
          const said = q('[data-said]')
          const setLine = (n) => {
            said.forEach((el, i) => el.classList.toggle('is-on', i <= n))
            q('[data-field]').forEach((el) => el.classList.toggle('is-on', Number(el.dataset.field) <= n))
          }
          setLine(-1)
          ScrollTrigger.create({
            trigger: '[data-intel]',
            start: desktop ? 'top top' : 'top 70%',
            end: desktop ? `+=${said.length * 55}%` : 'bottom 60%',
            pin: desktop ? '.pv-intel__stage' : false,
            onUpdate: (self) => setLine(Math.min(said.length - 1, Math.floor(self.progress * (said.length + 0.4)))),
            onLeave: () => setLine(said.length - 1),
            onLeaveBack: () => setLine(-1),
          })

          /* ── 5 · Discovery: an arched window opens into the full scene ── */
          const win = q('[data-window]')[0]
          if (win) {
            gsap.set(win, { '--wt': '14%', '--wx': desktop ? '34%' : '12%', '--wb': '24%', '--wr': '999px 999px 6px 6px', '--ws': 1.25 })
            gsap.set(['[data-window-label]', '[data-window-title]', '[data-window-sub]'], { opacity: 0, y: 30 })
            gsap.set('[data-window-shade]', { opacity: 0.25 })
            gsap.timeline({
              scrollTrigger: {
                trigger: '[data-discovery]',
                start: 'top top',
                end: desktop ? '+=140%' : '+=90%',
                pin: '.pv-discovery__stage',
                scrub: 0.8,
              },
            })
              .to(win, { '--wt': '0%', '--wx': '0%', '--wb': '0%', '--wr': '0px 0px 0px 0px', '--ws': 1, ease: 'power2.inOut', duration: 1 })
              .to('[data-window-shade]', { opacity: 1, duration: 0.5 }, 0.5)
              .to('[data-window-label]', { opacity: 1, y: 0, duration: 0.3 }, 0.6)
              .to('[data-window-title]', { opacity: 1, y: 0, duration: 0.4 }, 0.65)
              .to('[data-window-sub]', { opacity: 1, y: 0, duration: 0.35 }, 0.8)
              .to({}, { duration: 0.25 })
          }

          /* ── 5 · Gallery: vertical scroll drives a horizontal strip (desktop only) ── */
          const track = q('[data-track]')[0]
          if (track && desktop) {
            const distance = () => Math.max(0, track.scrollWidth - window.innerWidth)
            gsap.to(track, {
              x: () => -distance(),
              ease: 'none',
              scrollTrigger: {
                trigger: '[data-gallery]',
                start: 'top top',
                end: () => `+=${distance()}`,
                pin: '.pv-gallery__pin',
                scrub: 0.6,
                invalidateOnRefresh: true,
                onUpdate: (self) => gsap.set('[data-gallery-bar]', { scaleX: 0.08 + self.progress * 0.92 }),
              },
            })
          }

          /* ── 7 · Product: screen tilts up into place, detail slides over ── */
          gsap.fromTo(
            '[data-screen]',
            { rotateX: 22, y: 60, scale: 0.94 },
            { rotateX: 0, y: 0, scale: 1, ease: 'none', scrollTrigger: { trigger: '[data-product] .pv-product__stage', start: 'top 95%', end: 'top 30%', scrub: 0.6 } },
          )
          gsap.fromTo(
            '[data-screen-detail]',
            { yPercent: 40, opacity: 0 },
            { yPercent: 0, opacity: 1, ease: 'none', scrollTrigger: { trigger: '[data-product] .pv-product__stage', start: 'top 70%', end: 'top 15%', scrub: 0.6 } },
          )

          /* ── 9 · CTA: the frame opens from a narrow aperture as it arrives ── */
          gsap.fromTo(
            '[data-cta-frame]',
            { clipPath: 'inset(10% 8% 10% 8% round 24px)' },
            { clipPath: 'inset(0% 0% 0% 0% round 6px)', ease: 'none', scrollTrigger: { trigger: '[data-cta]', start: 'top 90%', end: 'top 10%', scrub: 0.6 } },
          )
          gsap.fromTo(
            '[data-cta-img]',
            { scale: 1.2 },
            { scale: 1, ease: 'none', scrollTrigger: { trigger: '[data-cta]', start: 'top bottom', end: 'bottom bottom', scrub: true } },
          )

          return () => window.removeEventListener('pv:intro-done', playIntro)
        },
      )

      // Fonts and lazy images change layout; re-measure once they settle.
      document.fonts?.ready.then(() => ScrollTrigger.refresh())
      const onLoad = () => ScrollTrigger.refresh()
      window.addEventListener('load', onLoad)
      return () => {
        window.removeEventListener('load', onLoad)
        mm.revert()
      }
    },
    { scope },
  )
}
