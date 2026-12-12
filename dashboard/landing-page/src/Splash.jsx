import { useEffect, useLayoutEffect, useRef } from 'react'
import gsap from 'gsap'
import { ScrollTrigger } from 'gsap/ScrollTrigger'
import { SPLASH_KEY } from './introState'

/*
 * The opening sequence: the Propview mark (an arched doorway with its light on)
 * drawn at architectural scale.
 *
 *   1  Midnight. The arch is drawn in a single hairline.
 *   2  The wordmark rises beneath it; the line "connects" while the hero loads.
 *   3  The light comes on: a lit doorway fills the arch from the threshold up.
 *   4  The arch opens into the hero's own frame and the doorway dissolves into
 *      the hero house, so the last frame of the intro is the first frame of the page.
 *
 * Plays once per session. Skipped for reduced motion. Never blocks: images that
 * fail or stall release it after a timeout, and visitors can skip at any point.
 */

function loadImage(src) {
  return new Promise((resolve) => {
    const img = new Image()
    img.onload = img.onerror = () => resolve()
    img.src = src
    if (img.complete) resolve()
  })
}

const WORD = 'Propview'

export default function Splash({ heroSrc, onDone }) {
  const root = useRef(null)
  const done = useRef(onDone)
  useEffect(() => {
    done.current = onDone
  }, [onDone])

  useLayoutEffect(() => {
    const el = root.current
    const q = gsap.utils.selector(el)
    const html = document.documentElement
    const prevOverflow = html.style.overflow
    html.style.overflow = 'hidden'

    const W = window.innerWidth
    const H = window.innerHeight
    const inset = Math.min(14, Math.max(8, W * 0.009))
    const mobile = W < 900

    // Arch geometry, in px, centred slightly above the middle so the wordmark sits beneath.
    const archH = Math.min(H * (mobile ? 0.46 : 0.56), 540)
    const archW = archH * 0.62
    const top = H * 0.46 - archH / 2
    const left = (W - archW) / 2
    const arch = { t: top, r: W - left - archW, b: H - top - archH, l: left, rt: archW / 2, rb: 3 }
    const full = { t: inset, r: inset, b: inset, l: inset, rt: 4, rb: 4 }
    const clip = { ...arch }
    const stage = q('[data-splash-stage]')[0]
    const applyClip = () => {
      stage.style.clipPath = `inset(${clip.t}px ${clip.r}px ${clip.b}px ${clip.l}px round ${clip.rt}px ${clip.rt}px ${clip.rb}px ${clip.rb}px)`
    }
    applyClip()

    // The outline is drawn in real pixels so the stroke-dash maths matches what is on screen.
    const outline = q('[data-splash-outline]')[0]
    Object.assign(outline.style, { left: `${left}px`, top: `${top}px`, width: `${archW}px`, height: `${archH}px` })
    outline.setAttribute('viewBox', `0 0 ${archW} ${archH}`)
    const r = archW / 2
    q('[data-splash-path]')[0].setAttribute('d', `M0.5 ${archH} V${r} A${r - 0.5} ${r - 0.5} 0 0 1 ${archW - 0.5} ${r} V${archH}`)
    q('[data-splash-word]')[0].style.top = `${top + archH + Math.max(20, H * 0.035)}px`

    const counter = { v: 0 }
    const countEl = q('[data-splash-count]')[0]
    const statusEl = q('[data-splash-status]')[0]
    const renderCount = () => {
      countEl.textContent = String(Math.round(counter.v)).padStart(3, '0')
    }

    const flags = { finished: false, ready: false, waiting: false }
    const finish = () => {
      if (flags.finished) return
      flags.finished = true
      try {
        sessionStorage.setItem(SPLASH_KEY, '1')
      } catch {
        /* private mode: the intro may replay, which is harmless */
      }
      html.style.overflow = prevOverflow
      ScrollTrigger.refresh()
      done.current?.()
    }

    // Ready = both the doorway and the hero image are decoded, or 2.6s has passed.
    const tl = gsap.timeline({ defaults: { ease: 'expo.out' }, onComplete: finish })
    Promise.race([
      Promise.all([loadImage('/landing/splash.webp'), loadImage(heroSrc)]),
      new Promise((res) => setTimeout(res, 2200)),
    ]).then(() => {
      flags.ready = true
      gsap.to(counter, { v: 100, duration: 0.5, ease: 'power2.out', onUpdate: renderCount })
      if (flags.waiting) tl.play()
    })

    const path = q('[data-splash-path]')[0]
    const len = path.getTotalLength()
    gsap.set(path, { strokeDasharray: len, strokeDashoffset: len })
    gsap.set(q('[data-splash-char]'), { yPercent: 115 })
    gsap.set(q('[data-splash-light]'), { clipPath: 'inset(100% 0% 0% 0%)' })
    gsap.set(q('[data-splash-hero]'), { opacity: 0 })

    tl.addLabel('draw', 0.25)
      // 1 · the hairline arch
      .to(path, { strokeDashoffset: 0, duration: 1.2, ease: 'power2.inOut' }, 'draw')
      .to(counter, { v: 64, duration: 1.3, ease: 'power1.out', onUpdate: renderCount }, 'draw')
      .from(q('[data-splash-meta]'), { opacity: 0, y: 8, duration: 0.8, stagger: 0.08 }, 'draw+=0.1')
      // 2 · the wordmark
      .to(q('[data-splash-char]'), { yPercent: 0, duration: 0.9, stagger: 0.04 }, 'draw+=0.5')
      // Hold here only if the images are still loading.
      .addPause('-=0.15', () => {
        if (flags.ready) tl.play()
        else flags.waiting = true
      })
      .addLabel('light')
      // 3 · the light comes on
      .add(() => {
        statusEl.textContent = 'Answered'
      }, 'light')
      .to(q('[data-splash-light]'), { clipPath: 'inset(0% 0% 0% 0%)', duration: 0.9, ease: 'expo.inOut' }, 'light')
      .fromTo(q('[data-splash-light] img'), { scale: 1.35 }, { scale: 1.12, duration: 1.8, ease: 'power2.out' }, 'light')
      .to(outline, { opacity: 0, duration: 0.5 }, 'light+=0.5')
      // 4 · the arch opens into the hero frame
      .addLabel('open', 'light+=0.8')
      .to(q('[data-splash-word] > span'), { yPercent: -40, opacity: 0, duration: 0.7, ease: 'power2.in', stagger: 0.02 }, 'open')
      .to(q('[data-splash-meta]'), { opacity: 0, duration: 0.4 }, 'open')
      .to(clip, { ...full, duration: 1.15, ease: 'expo.inOut', onUpdate: applyClip }, 'open+=0.1')
      .to(q('[data-splash-light] img'), { scale: 1, duration: 1.15, ease: 'expo.inOut' }, 'open+=0.1')
      .to(q('[data-splash-hero]'), { opacity: 1, duration: 0.6, ease: 'power1.inOut' }, 'open+=0.35')
      .to(el, { opacity: 0, duration: 0.3, ease: 'none' }, '+=0.05')

    // Skip: jump to the final frame (which matches the hero), then hand over.
    const skip = () => tl.progress(1)
    const onKey = (e) => {
      if (e.key === 'Escape' || e.key === 'Enter' || e.key === ' ') skip()
    }
    window.addEventListener('keydown', onKey)
    q('[data-splash-skip]')[0].addEventListener('click', skip)
    // Absolute fail-safe: the intro can never trap a visitor.
    const failsafe = setTimeout(skip, 9000)

    return () => {
      clearTimeout(failsafe)
      window.removeEventListener('keydown', onKey)
      tl.kill()
      html.style.overflow = prevOverflow
    }
  }, [heroSrc])

  return (
    <div className="pv-splash" ref={root} role="dialog" aria-label="Propview introduction" aria-live="polite">
      <div className="pv-splash__stage" data-splash-stage>
        <div className="pv-splash__light" data-splash-light>
          <img src="/landing/splash.webp" alt="" decoding="async" fetchPriority="high" />
        </div>
        {/* The final frame mirrors the hero exactly, so the handover is invisible. */}
        <div className="pv-splash__hero" data-splash-hero>
          <img src={heroSrc} alt="" className="pv-hero__img" decoding="async" />
          <div className="pv-hero__shade" />
        </div>
      </div>

      <svg className="pv-splash__outline" data-splash-outline aria-hidden="true">
        <path data-splash-path />
      </svg>

      <p className="pv-splash__word" data-splash-word aria-hidden="true">
        {WORD.split('').map((c, i) => (
          <span key={i}><span data-splash-char>{c}</span></span>
        ))}
      </p>

      <div className="pv-splash__meta pv-splash__meta--tl" data-splash-meta>
        <span className="pv-pulse" /> Line 01
      </div>
      <div className="pv-splash__meta pv-splash__meta--bl" data-splash-meta>
        <span data-splash-status>Connecting</span>
        <span className="pv-splash__count" data-splash-count>000</span>
      </div>
      <button type="button" className="pv-splash__meta pv-splash__meta--br pv-splash__skip" data-splash-meta data-splash-skip>
        Skip intro
      </button>
    </div>
  )
}
