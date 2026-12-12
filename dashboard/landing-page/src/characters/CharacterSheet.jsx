import { useLayoutEffect, useRef } from 'react'
import Agent from './Agent'
import Buyer from './Buyer'
import Consultant from './Consultant'
import { AGENT_POSES, BUYER_POSES, CONSULTANT_POSES } from './poses'
import { rig } from './rig'
import '../landing.css'
import '../story/story.css'

/*
 * Dev-only design sheet (/dev/characters). Renders the shipped components in
 * every named pose and expression, so reviewing the sheet reviews the real assets.
 * landing-page/scripts/capture-character-sheet.mjs screenshots it.
 */
const CAST = [
  { name: 'Meera — buyer', Comp: Buyer, poses: BUYER_POSES, expressions: ['neutral', 'smile', 'talk'] },
  { name: 'Lumen — Propview agent', Comp: Agent, poses: AGENT_POSES, expressions: ['neutral', 'smile', 'talk', 'hmm'] },
  { name: 'Arjun — consultant', Comp: Consultant, poses: CONSULTANT_POSES, expressions: ['neutral', 'smile', 'talk'] },
]

function Cell({ Comp, poses, pose, expression, label }) {
  const ref = useRef(null)
  useLayoutEffect(() => {
    const r = rig(ref.current.querySelector('svg'))
    r.pose(poses, pose, { duration: 0 })
    r.express(expression, { duration: 0 })
    const phone = r.parts.get('phone')
    if (phone && pose.startsWith('phone')) phone.setAttribute('opacity', '1')
  }, [poses, pose, expression])
  return (
    <figure className="pv-sheet__cell" ref={ref}>
      <Comp />
      <figcaption>{label}</figcaption>
    </figure>
  )
}

export default function CharacterSheet() {
  return (
    <div className="pv pv-sheet">
      <h1>Propview cast · design sheet</h1>
      {CAST.map(({ name, Comp, poses, expressions }) => (
        <section key={name}>
          <h2>{name}</h2>
          <div className="pv-sheet__row">
            {Object.keys(poses).map((p) => (
              <Cell key={p} Comp={Comp} poses={poses} pose={p} expression="neutral" label={p} />
            ))}
          </div>
          <div className="pv-sheet__row pv-sheet__row--faces">
            {expressions.map((e) => (
              <Cell key={e} Comp={Comp} poses={poses} pose={Object.keys(poses)[0]} expression={e} label={`:${e}`} />
            ))}
          </div>
        </section>
      ))}
    </div>
  )
}
