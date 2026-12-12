// Character rig runtime: turns a layered SVG character into a GSAP puppet.
// Conventions are documented in ./README.md.
//
// Joints do NOT use GSAP's svgOrigin. svgOrigin caches its pivot on the element
// and compounds when a rig is rebuilt (React StrictMode, responsive matchMedia
// re-runs), which tore limbs off in testing. Instead each joint is a tiny state
// object whose setters write `translate(x y) rotate(r px py) scale(...)` straight
// to the transform attribute: deterministic however many times it's rebuilt.
// GSAP tweens the joint object like any other target.
import gsap from 'gsap'
import { CustomEase } from 'gsap/CustomEase'
import { CustomWiggle } from 'gsap/CustomWiggle'
import { DrawSVGPlugin } from 'gsap/DrawSVGPlugin'
import { MorphSVGPlugin } from 'gsap/MorphSVGPlugin'
import { MotionPathPlugin } from 'gsap/MotionPathPlugin'

gsap.registerPlugin(CustomEase, CustomWiggle, DrawSVGPlugin, MorphSVGPlugin, MotionPathPlugin)
CustomWiggle.create('pv-settle', { wiggles: 3, type: 'easeOut' })

function makeJoint(el) {
  const [px, py] = (el.dataset.pivot || '0 0').split(/[\s,]+/).map(Number)
  const s = { rotation: 0, x: 0, y: 0, scaleX: 1, scaleY: 1 }
  const apply = () => {
    let t = `translate(${s.x} ${s.y}) rotate(${s.rotation} ${px} ${py})`
    if (s.scaleX !== 1 || s.scaleY !== 1) t += ` translate(${px} ${py}) scale(${s.scaleX} ${s.scaleY}) translate(${-px} ${-py})`
    el.setAttribute('transform', t)
  }
  el.removeAttribute('transform')
  const joint = {}
  Object.keys(s).forEach((k) => {
    Object.defineProperty(joint, k, {
      get: () => s[k],
      set: (v) => {
        s[k] = v
        apply()
      },
      enumerable: true,
    })
  })
  joint.el = el
  return joint
}

/**
 * Prepare a character. Every `[data-part]` is addressable by name. Parts with a
 * `data-pivot="x y"` (artboard units), plus `body`, become joints that rotate,
 * translate and scale around that point; children follow their parents.
 *
 *   const r = rig(svgEl)
 *   gsap.to(r.joint('arm-r.upper'), { rotation: -30 })   // transforms: joints
 *   gsap.to(r.part('phone'), { opacity: 1 })              // paint/attrs: parts
 *   r.express('smile'); r.pose(POSES, 'greet')
 */
export function rig(root) {
  const parts = new Map()
  const joints = new Map()
  root.querySelectorAll('[data-part]').forEach((el) => {
    parts.set(el.dataset.part, el)
    if (el.dataset.pivot || el.dataset.part === 'body') joints.set(el.dataset.part, makeJoint(el))
  })

  const part = (name) => {
    const el = parts.get(name)
    if (!el) throw new Error(`rig: no part "${name}" in ${root.id || 'character'}`)
    return el
  }
  const joint = (name) => {
    const j = joints.get(name)
    if (!j) throw new Error(`rig: "${name}" is not a joint (give it a data-pivot)`)
    return j
  }

  // Expressions: each feature (mouth, brow-l…) has a live path `[data-part="mouth"]`
  // and hidden targets `[data-shape="mouth:smile"]`.
  const express = (name, vars = {}) => {
    const tl = gsap.timeline()
    root.querySelectorAll(`[data-shape$=":${name}"]`).forEach((target) => {
      const feature = target.dataset.shape.split(':')[0]
      if (parts.has(feature)) {
        tl.to(parts.get(feature), { morphSVG: target, duration: 0.35, ease: 'power2.inOut', ...vars }, 0)
      }
    })
    return tl
  }

  /** Move to a named pose (./poses.js). Joints the pose doesn't mention return to rest. */
  const pose = (library, name, vars = {}) => {
    const target = library[name]
    if (!target) throw new Error(`rig: unknown pose "${name}"`)
    const tl = gsap.timeline()
    const touched = new Set()
    Object.values(library).forEach((p) => Object.keys(p).forEach((k) => touched.add(k)))
    touched.forEach((n) => {
      if (!joints.has(n)) return
      const t = target[n] || {}
      tl.to(joints.get(n), { rotation: t.rotation ?? 0, x: t.x ?? 0, y: t.y ?? 0, duration: 0.5, ease: 'power2.inOut', ...vars }, 0)
    })
    return tl
  }

  return { root, parts, joints, part, joint, express, pose }
}

export const reducedMotion = () =>
  typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches
