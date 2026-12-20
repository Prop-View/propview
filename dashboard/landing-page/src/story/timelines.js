import gsap from 'gsap'
import { AGENT_POSES, BUYER_POSES, CONSULTANT_POSES } from '../characters/poses'
import { rig } from '../characters/rig'
import { QA } from './data'

/*
 * Choreography for the Propview film. One builder per chapter; each returns a
 * timeline that starts from the chapter's opening state, so chapters can be
 * scrubbed inside the master, or jumped to their final frame for the
 * reduced-motion storyboard. Durations are in "beats" (scroll maps them linearly).
 */

const actors = (scene) => {
  const map = {}
  scene.querySelectorAll('[data-actor]').forEach((el) => {
    map[el.dataset.actor] = { el, r: rig(el.querySelector('svg')) }
  })
  return map
}

/* A walk: alternating strides, a gentle bob, then settle into stand. */
function walk(a, poses, steps, stepDur = 0.42) {
  const tl = gsap.timeline()
  for (let i = 0; i < steps; i++) tl.add(a.r.pose(poses, i % 2 ? 'stride-b' : 'stride-a', { duration: stepDur, ease: 'sine.inOut' }))
  tl.add(a.r.pose(poses, 'stand', { duration: stepDur * 0.9, ease: 'back.out(2)' }))
  tl.to(a.r.joint('body'), { y: -5, duration: stepDur / 2, ease: 'sine.inOut', yoyo: true, repeat: steps * 2 - 1 }, 0)
  return tl
}

/* Lip flap plus, for Lumen, the chest waveform. */
function talk(a, beats, dur = 0.22) {
  const tl = gsap.timeline()
  for (let i = 0; i < beats; i++) {
    tl.add(a.r.express(i % 2 ? 'neutral' : 'talk', { duration: dur }))
  }
  tl.add(a.r.express('neutral', { duration: dur }))
  const bars = a.r.root.querySelectorAll('[data-part^="bar-"]')
  if (bars.length) {
    tl.to(bars, {
      scaleY: (i) => [0.4, 1.3, 0.7, 1.5, 0.5][i],
      transformOrigin: '50% 50%',
      duration: dur,
      yoyo: true,
      repeat: beats,
      stagger: { each: 0.04, from: 'center' },
      ease: 'sine.inOut',
    }, 0)
  }
  return tl
}

/* Speech: the bubble springs from its tail, then the words arrive at speaking pace. */
function say(bubble, dur = 1) {
  const words = bubble.querySelectorAll('.pv-word-say')
  return gsap.timeline()
    .fromTo(bubble, { autoAlpha: 0, scale: 0.8, y: 12 }, { autoAlpha: 1, scale: 1, y: 0, duration: 0.45, ease: 'back.out(1.8)' })
    .fromTo(words, { opacity: 0.12 }, { opacity: 1, duration: 0.2, stagger: dur / Math.max(words.length, 1), ease: 'none' }, 0.15)
}
const unsay = (els) => gsap.to(els, { autoAlpha: 0, y: -8, scale: 0.96, duration: 0.35, ease: 'power2.in' })

/* ───────────── 01 · The call ───────────── */
export function streetTimeline(scene) {
  const { buyer } = actors(scene)
  const q = gsap.utils.selector(scene)
  const b = buyer.r
  const tl = gsap.timeline()

  gsap.set(buyer.el, { xPercent: -330 })
  gsap.set(b.part('phone'), { opacity: 0 })
  gsap.set(q('[data-callcard]'), { autoAlpha: 0, scale: 0.4, y: 40 })

  tl.addLabel('walk')
    .add(walk(buyer, BUYER_POSES, 7), 'walk')
    .to(buyer.el, { xPercent: 0, duration: 7 * 0.42 + 0.3, ease: 'power1.out' }, 'walk')
    // She notices the tower: a beat of stillness, then the look up.
    .addLabel('notice', '+=0.3')
    .add(b.pose(BUYER_POSES, 'look-up', { duration: 0.7 }), 'notice')
    .add(b.express('lift', { duration: 0.4 }), 'notice+=0.3')
    .to(q('[data-window]:not(.is-lit)').slice(0, 14), { fill: '#eba35f', duration: 0.18, stagger: { each: 0.06, from: 'random' } }, 'notice+=0.2')
    .add(b.express('smile', { duration: 0.4 }), 'notice+=0.9')
    // The phone comes out (anticipation dip, then lift).
    .addLabel('phone', '+=0.4')
    .to(b.joint('body'), { y: 4, duration: 0.2, yoyo: true, repeat: 1, ease: 'sine.inOut' }, 'phone')
    .add(b.pose(BUYER_POSES, 'phone-look', { duration: 0.8, ease: 'back.out(1.4)' }), 'phone')
    .to(b.part('phone'), { opacity: 1, duration: 0.25 }, 'phone+=0.35')
    .add(b.express('neutral', { duration: 0.3 }), 'phone+=0.4')
    // Tap.
    .addLabel('tap', '+=0.3')
    .add(b.pose(BUYER_POSES, 'phone-tap', { duration: 0.25 }), 'tap')
    .to(b.part('phone-screen'), { fill: '#eba35f', duration: 0.15, yoyo: true, repeat: 1 }, 'tap+=0.1')
    .to(b.part('phone-call'), { scale: 1.6, transformOrigin: '50% 50%', duration: 0.15, yoyo: true, repeat: 1 }, 'tap+=0.1')
    // It rings.
    .addLabel('ring', '+=0.2')
    .add(b.pose(BUYER_POSES, 'phone-talk', { duration: 0.5 }), 'ring')
    .to(b.part('rings'), { opacity: 1, duration: 0.2 }, 'ring')
    .fromTo(b.part('rings'), { scale: 0.8, transformOrigin: '50% 50%' }, { scale: 1.15, duration: 0.35, yoyo: true, repeat: 5, ease: 'sine.inOut' }, 'ring')
    .to(b.joint('hand-f'), { x: 1.5, duration: 0.05, yoyo: true, repeat: 15, ease: 'none' }, 'ring+=0.1')
    // The ringing phone becomes the card that carries us into Lumen's room.
    .to(q('[data-callcard]'), { autoAlpha: 1, scale: 1, y: 0, duration: 0.8, ease: 'back.out(1.6)' }, 'ring+=0.9')
    .to({}, { duration: 0.4 })
  return tl
}

/* ───────────── 02 + 03 · Answered, then the brief ───────────── */
export function roomTimeline(scene, { portrait = false } = {}) {
  const { agent, caller } = actors(scene)
  const q = gsap.utils.selector(scene)
  const A = agent.r
  const C = caller.r
  const tl = gsap.timeline()

  gsap.set(C.part('phone'), { opacity: 1 })
  C.pose(BUYER_POSES, 'phone-talk', { duration: 0 })
  gsap.set(q('[data-bubble], [data-brief], [data-token], [data-connected], [data-stamp]'), { autoAlpha: 0 })
  gsap.set(q('[data-row-brief]'), { opacity: 0.22 })
  gsap.set(q('[data-row-brief] .pv-brief__value'), { clipPath: 'inset(0 100% 0 0)' })
  gsap.set(agent.el, { xPercent: 70, yPercent: -6, scale: 0.5, autoAlpha: 0 })
  gsap.set(q('[data-porthole]'), { clipPath: 'inset(100% 0% 0% 0% round 999px 999px 8px 8px)' })
  gsap.set(q('[data-wave]'), { drawSVG: '0%' })

  // Answer — Lumen steps out of the doorway.
  tl.addLabel('answer')
    .to(q('[data-porthole]'), { clipPath: 'inset(0% 0% 0% 0% round 999px 999px 8px 8px)', duration: 0.9, ease: 'expo.out' }, 'answer')
    .to(agent.el, { autoAlpha: 1, duration: 0.3 }, 'answer+=0.2')
    .to(agent.el, { yPercent: 4, scale: 0.46, duration: 0.25, ease: 'power2.in' }, 'answer+=0.2')
    .to(agent.el, { xPercent: 0, yPercent: 0, scale: 1, duration: 1.1, ease: 'back.out(1.5)' }, 'answer+=0.45')
    .add(A.pose(AGENT_POSES, 'greet', { duration: 0.5, ease: 'back.out(2)' }), 'answer+=1.2')
    .add(A.express('smile', { duration: 0.3 }), 'answer+=1.3')
    .to(q('[data-connected]'), { autoAlpha: 1, y: 0, duration: 0.4 }, 'answer+=1.5')
    .to(q('[data-wave]'), { drawSVG: '100%', duration: 0.9, stagger: 0.15, ease: 'power2.out' }, 'answer+=1.6')
    .add(A.pose(AGENT_POSES, 'listen', { duration: 0.5 }), 'answer+=2.2')
    .add(say(q('[data-bubble="hello"]')[0], 1.1), 'answer+=2.3')
    .add(talk(caller, 5), 'answer+=2.4')
    .add(A.pose(AGENT_POSES, 'present', { duration: 0.55, ease: 'back.out(1.6)' }), 'answer+=3.9')
    .add(say(q('[data-bubble="welcome"]')[0], 1.6), 'answer+=4.0')
    .add(talk(agent, 8), 'answer+=4.1')
    .add(C.express('smile', { duration: 0.3 }), 'answer+=5.2')
    .add(unsay(q('[data-bubble="hello"], [data-bubble="welcome"]')), 'answer+=6.4')

  // The sound wave breathes for the whole call.
  tl.to(q('[data-wave="a"]'), { morphSVG: q('[data-wave-alt="a"]')[0], duration: 0.6, yoyo: true, repeat: 33, ease: 'sine.inOut' }, 'answer+=2.4')
  tl.to(q('[data-wave="b"]'), { morphSVG: q('[data-wave-alt="b"]')[0], duration: 0.6, yoyo: true, repeat: 33, ease: 'sine.inOut' }, 'answer+=2.4')

  // The brief — Lumen steps aside and opens a fresh brief.
  tl.addLabel('brief', 'answer+=6.9')
    .to(agent.el, portrait ? { yPercent: 6, scale: 0.86, duration: 0.8, ease: 'power3.inOut' } : { xPercent: -38, duration: 0.9, ease: 'power3.inOut' }, 'brief')
    .add(A.pose(AGENT_POSES, 'hold', { duration: 0.5 }), 'brief+=0.3')
    .fromTo(q('[data-brief]'), { autoAlpha: 0, y: 40, rotation: 4 }, { autoAlpha: 1, y: 0, rotation: -1.5, duration: 0.9, ease: 'back.out(1.4)' }, 'brief+=0.4')

  QA.forEach((_, i) => {
    const at = `brief+=${1.5 + i * 3.1}`
    const row = q('[data-row-brief]')[i]
    const token = q('[data-token]')[i]
    const answer = q(`[data-bubble="a${i}"]`)[0]
    // Lumen asks.
    tl.add(A.pose(AGENT_POSES, i % 2 ? 'offer' : 'present', { duration: 0.45, ease: 'back.out(1.6)' }), at)
      .add(say(q(`[data-bubble="q${i}"]`)[0], 0.8), at)
      .add(talk(agent, 5), at)
      // Meera answers; Lumen listens.
      .add(A.pose(AGENT_POSES, 'listen', { duration: 0.4 }), `${at}+=1.1`)
      .add(A.express('hmm', { duration: 0.25 }), `${at}+=1.15`)
      .add(say(answer, 0.5), `${at}+=1.2`)
      .add(talk(caller, 3), `${at}+=1.25`)
      // The answer becomes a token and lands in the brief.
      .fromTo(token, {
        autoAlpha: 0, scale: 0.4,
        x: () => center(answer).x - center(token).x0,
        y: () => center(answer).y - center(token).y0,
      }, { autoAlpha: 1, scale: 1.15, duration: 0.3, ease: 'back.out(2)', immediateRender: false }, `${at}+=1.9`)
      .to(token, { x: 0, duration: 0.75, ease: 'power2.inOut' }, `${at}+=2.2`)
      .to(token, { y: 0, duration: 0.75, ease: 'back.in(1.3)' }, `${at}+=2.2`)
      .to(token, { autoAlpha: 0, scale: 0.6, duration: 0.2 }, `${at}+=2.9`)
      .to(row, { opacity: 1, duration: 0.25 }, `${at}+=2.85`)
      .to(row.querySelector('.pv-brief__value'), { clipPath: 'inset(0 0% 0 0)', duration: 0.5, ease: 'power2.out' }, `${at}+=2.9`)
      .add(A.express('smile', { duration: 0.25 }), `${at}+=2.9`)
      .add(A.pose(AGENT_POSES, 'hold', { duration: 0.4 }), `${at}+=2.9`)
      .add(unsay(q(`[data-bubble="q${i}"], [data-bubble="a${i}"]`)), `${at}+=2.8`)
  })

  // Scored.
  tl.addLabel('scored', `brief+=${1.5 + QA.length * 3.1}`)
    .fromTo(q('[data-stamp]'), { autoAlpha: 0, scale: 1.8, rotation: -14 }, { autoAlpha: 1, scale: 1, rotation: -4, duration: 0.45, ease: 'back.out(2.2)' }, 'scored')
    .add(A.pose(AGENT_POSES, 'present', { duration: 0.5, ease: 'back.out(1.8)' }), 'scored')
    .to({}, { duration: 0.8 })
  return tl
}

/* Element centre relative to its untransformed layout box, for token flights. */
function center(el) {
  const r = el.getBoundingClientRect()
  const t = gsap.getProperty(el, 'x') || 0
  const u = gsap.getProperty(el, 'y') || 0
  return { x: r.left + r.width / 2, y: r.top + r.height / 2, x0: r.left + r.width / 2 - t, y0: r.top + r.height / 2 - u }
}

/* ───────────── 04 · Discovery ───────────── */
export function districtTimeline(scene) {
  const { scout, viewer } = actors(scene)
  const q = gsap.utils.selector(scene)
  const S = scout.r
  const tl = gsap.timeline()

  gsap.set(q('.pv-block'), { scaleY: 0, transformOrigin: '50% 100%' })
  gsap.set(q('[data-pin]'), { autoAlpha: 0, y: -30 })
  gsap.set(scout.el, { yPercent: -70, autoAlpha: 0 })
  gsap.set(q('[data-brief-mini], [data-preview], [data-porthole-small]'), { autoAlpha: 0 })
  gsap.set(viewer.r.part('phone'), { opacity: 1 })
  viewer.r.pose(BUYER_POSES, 'phone-look', { duration: 0 })

  tl.addLabel('rise')
    .to(q('.pv-block'), { scaleY: 1, duration: 0.9, ease: 'back.out(1.5)', stagger: { each: 0.09, from: 'center' } }, 'rise')
    .to(scout.el, { autoAlpha: 1, yPercent: 0, duration: 1.1, ease: 'back.out(1.3)' }, 'rise+=0.4')
    .add(S.pose(AGENT_POSES, 'hold', { duration: 0.5 }), 'rise+=0.9')
    .fromTo(q('[data-brief-mini]'), { autoAlpha: 0, y: 20 }, { autoAlpha: 1, y: 0, duration: 0.5 }, 'rise+=1.3')
    // The search: a beam sweeps the district, Lumen's gaze follows.
    .addLabel('scan', 'rise+=2')
    .set(q('[data-beam]'), { svgOrigin: '800 390', rotation: -32 }, 'scan')
    .to(q('[data-beam]'), { opacity: 1, duration: 0.3 }, 'scan')
    .to(q('[data-beam]'), { rotation: 32, duration: 1.8, ease: 'sine.inOut' }, 'scan')
    .to(q('[data-beam]'), { rotation: 0, duration: 0.8, ease: 'sine.inOut' }, 'scan+=1.8')
    .to(S.part('eyes'), { x: -6, duration: 0.3 }, 'scan')
    .to(S.part('eyes'), { x: 6, duration: 1.5, ease: 'sine.inOut' }, 'scan+=0.3')
    .to(S.part('eyes'), { x: 0, duration: 0.6 }, 'scan+=1.9')
    .to(S.joint('body'), { rotation: 6, duration: 1.8, ease: 'sine.inOut', yoyo: true, repeat: 1 }, 'scan')
    // Only what fits.
    .addLabel('match', 'scan+=2.7')
    .to(q('.pv-block:not([data-match])'), { opacity: 0.28, duration: 0.5, stagger: 0.03 }, 'match')
    .to(q('[data-beam]'), { opacity: 0, duration: 0.4 }, 'match')
    .to(q('[data-pin]'), { autoAlpha: 1, y: 0, duration: 0.6, ease: 'bounce.out', stagger: 0.18 }, 'match+=0.2')
    .add(S.express('smile', { duration: 0.3 }), 'match+=0.4')
    .add(S.pose(AGENT_POSES, 'present', { duration: 0.5, ease: 'back.out(1.8)' }), 'match+=0.5')
    // Previews rise from the model, like cards drawn from the city.
    .fromTo(q('[data-preview]'), { autoAlpha: 0, y: 60, rotationX: -40, transformPerspective: 600 }, { autoAlpha: 1, y: 0, rotationX: 0, duration: 0.8, ease: 'back.out(1.4)', stagger: 0.25 }, 'match+=1.1')
    .fromTo(q('[data-porthole-small]'), { autoAlpha: 0, scale: 0.8 }, { autoAlpha: 1, scale: 1, duration: 0.5, ease: 'back.out(1.6)' }, 'match+=1.8')
    .add(viewer.r.express('smile', { duration: 0.3 }), 'match+=2.4')
    // She likes Option B.
    .to(q('[data-preview="b"]'), { y: -14, duration: 0.5, ease: 'back.out(2)' }, 'match+=2.9')
    .to(q('[data-preview="b"]'), { '--picked': 1, duration: 0.4 }, 'match+=2.9')
    .to(q('[data-preview="a"], [data-preview="c"]'), { opacity: 0.55, duration: 0.4 }, 'match+=2.9')
    .to({}, { duration: 0.8 })
  return tl
}

/* ───────────── 05 · Handoff ───────────── */
export function handoffTimeline(scene) {
  const { meera, helper, consultant } = actors(scene)
  const q = gsap.utils.selector(scene)
  const M = meera.r
  const H = helper.r
  const K = consultant.r
  const tl = gsap.timeline()

  gsap.set(M.part('phone'), { opacity: 1 })
  M.pose(BUYER_POSES, 'phone-look', { duration: 0 })
  gsap.set(consultant.el, { xPercent: 320 }) // starts offstage right; only his drawing is mirrored
  gsap.set(q('[data-ticket], [data-visit], [data-finale]'), { autoAlpha: 0 })
  gsap.set(q('[data-thread]'), { drawSVG: '0%' })
  gsap.set(helper.el, { autoAlpha: 1, scale: 1 })

  tl.addLabel('summary')
    .add(H.pose(AGENT_POSES, 'hold', { duration: 0.5 }), 'summary')
    .fromTo(q('[data-ticket]'), { autoAlpha: 0, scale: 0.3, y: 30 }, { autoAlpha: 1, scale: 1, y: 0, duration: 0.7, ease: 'back.out(1.6)' }, 'summary+=0.3')
    .add(H.express('smile', { duration: 0.3 }), 'summary+=0.5')
    // Arjun walks in.
    .addLabel('arrive', 'summary+=1')
    .add(walk(consultant, CONSULTANT_POSES, 7), 'arrive')
    .to(consultant.el, { xPercent: 0, duration: 7 * 0.42 + 0.3, ease: 'power1.out' }, 'arrive')
    // Lumen hands over the summary.
    .addLabel('handover', 'arrive+=3.4')
    .add(K.pose(CONSULTANT_POSES, 'reach', { duration: 0.5, ease: 'back.out(1.6)' }), 'handover')
    .add(H.pose(AGENT_POSES, 'offer', { duration: 0.5, ease: 'back.out(1.6)' }), 'handover')
    .to(q('[data-ticket]'), { x: () => ticketTravel(scene).x, duration: 1.1, ease: 'power2.inOut' }, 'handover+=0.2')
    .to(q('[data-ticket]'), { y: () => ticketTravel(scene).y, duration: 1.1, ease: 'back.in(1.2)' }, 'handover+=0.2')
    .to(q('[data-ticket]'), { scale: 0.5, autoAlpha: 0, duration: 0.25 }, 'handover+=1.25')
    .add(K.pose(CONSULTANT_POSES, 'read', { duration: 0.6 }), 'handover+=1.3')
    .to(K.part('tablet-screen'), { fill: '#eba35f', duration: 0.3 }, 'handover+=1.5')
    .add(K.express('lift', { duration: 0.3 }), 'handover+=1.8')
    .add(K.express('smile', { duration: 0.3 }), 'handover+=2.1')
    .to(K.joint('head'), { rotation: 5, duration: 0.18, yoyo: true, repeat: 3, ease: 'sine.inOut' }, 'handover+=2.2')
    .add(H.pose(AGENT_POSES, 'rest', { duration: 0.5 }), 'handover+=1.4')
    // The viewing is booked; Meera's phone buzzes with the confirmation.
    .addLabel('booked', 'handover+=2.8')
    .fromTo(q('[data-visit]'), { autoAlpha: 0, y: 30, scale: 0.9 }, { autoAlpha: 1, y: 0, scale: 1, duration: 0.7, ease: 'back.out(1.6)' }, 'booked')
    .to(M.part('phone-screen'), { fill: '#eba35f', duration: 0.2 }, 'booked+=0.4')
    .to(M.part('rings'), { opacity: 1, duration: 0.15, yoyo: true, repeat: 3 }, 'booked+=0.4')
    .add(M.express('smile', { duration: 0.3 }), 'booked+=0.6')
    // Buyer and consultant, connected.
    .to(q('[data-thread]'), { drawSVG: '100%', duration: 1.2, ease: 'power2.inOut' }, 'booked+=1')
    .add(K.pose(CONSULTANT_POSES, 'wave', { duration: 0.6, ease: 'back.out(1.6)' }), 'booked+=1.6')
    .add(M.pose(BUYER_POSES, 'point', { duration: 0.6, ease: 'back.out(1.6)' }), 'booked+=1.8')
    // Lumen goes home: back into the doorway, which becomes the mark.
    .addLabel('home', 'booked+=2.8')
    .to(q('[data-visit]'), { autoAlpha: 0, y: -10, duration: 0.4 }, 'home')
    .to(helper.el, { xPercent: () => homeShift(scene), yPercent: 10, scale: 0.25, duration: 1.3, ease: 'power3.in' }, 'home')
    .to(helper.el, { autoAlpha: 0, duration: 0.3 }, 'home+=1.1')
    .to(q('[data-door-glow]'), { opacity: 0.35, duration: 0.35, yoyo: true, repeat: 1, ease: 'sine.inOut' }, 'home+=1.15')
    .to(q('[data-env="door-spill"]'), { opacity: 0.32, duration: 0.6 }, 'home+=1.15')
    .fromTo(q('[data-finale]'), { autoAlpha: 0, y: 30 }, { autoAlpha: 1, y: 0, duration: 0.9, ease: 'expo.out' }, 'home+=1.6')
    .to({}, { duration: 1.2 })
  return tl
}

function ticketTravel(scene) {
  const t = scene.querySelector('[data-ticket]').getBoundingClientRect()
  const hand = scene.querySelector('[data-actor="consultant"]').getBoundingClientRect()
  return { x: hand.left + hand.width * 0.3 - (t.left + t.width / 2), y: hand.top + hand.height * 0.45 - (t.top + t.height / 2) }
}
function homeShift(scene) {
  const h = scene.querySelector('[data-actor="helper"]').getBoundingClientRect()
  const d = scene.querySelector('[data-door]').getBoundingClientRect()
  return ((d.left + d.width / 2 - (h.left + h.width / 2)) / h.width) * 100
}

export const CHAPTERS = [
  { id: 'call', label: 'The call', title: 'A buyer with a home in mind, and one question.' },
  { id: 'answer', label: 'Answered', title: 'Picked up on the first ring.' },
  { id: 'brief', label: 'The brief', title: 'What they want, understood as they say it.' },
  { id: 'search', label: 'The search', title: 'Hundreds of listings, narrowed to the few that fit.' },
  { id: 'handoff', label: 'The handoff', title: 'A viewing booked, a consultant ready.' },
]
