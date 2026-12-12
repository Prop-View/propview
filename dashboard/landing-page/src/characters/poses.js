// Named key poses: part -> transform. Scenes tween between these with rig.pose(),
// and the design sheet renders each one, so the sheet always shows shipped poses.
const ZERO = { rotation: 0, x: 0, y: 0 }

export const BUYER_POSES = {
  stand: {},
  'stride-a': { 'leg-f.upper': { rotation: -20 }, 'leg-f.lower': { rotation: 14 }, 'leg-b.upper': { rotation: 16 }, 'leg-b.lower': { rotation: 8 }, 'arm-f.upper': { rotation: 14 }, 'arm-b.upper': { rotation: -14 } },
  'stride-b': { 'leg-f.upper': { rotation: 16 }, 'leg-f.lower': { rotation: 8 }, 'leg-b.upper': { rotation: -20 }, 'leg-b.lower': { rotation: 14 }, 'arm-f.upper': { rotation: -14 }, 'arm-b.upper': { rotation: 14 } },
  'look-up': { head: { rotation: -9 } },
  // Forearm folds up so the phone sits upright in front of the chest; the hand counter-rotates to keep it level.
  'phone-look': { 'arm-f.upper': { rotation: -6 }, 'arm-f.lower': { rotation: -158 }, 'hand-f': { rotation: 164 }, head: { rotation: 8 } },
  'phone-tap': { 'arm-f.upper': { rotation: -6 }, 'arm-f.lower': { rotation: -158 }, 'hand-f': { rotation: 170 }, head: { rotation: 10 } },
  'phone-talk': { 'arm-f.upper': { rotation: -10 }, 'arm-f.lower': { rotation: -164 }, 'hand-f': { rotation: 172 }, head: { rotation: 0 } },
  point: { 'arm-f.upper': { rotation: -78 }, 'arm-f.lower': { rotation: -18 }, head: { rotation: -3 } },
}

export const AGENT_POSES = {
  rest: {},
  greet: { 'arm-r.upper': { rotation: -118 }, 'arm-r.lower': { rotation: -28 } },
  listen: { 'arm-l.upper': { rotation: 30 }, 'arm-l.lower': { rotation: 40 }, body: { rotation: -4 } },
  present: { 'arm-l.upper': { rotation: 62 }, 'arm-l.lower': { rotation: 18 }, 'arm-r.upper': { rotation: -62 }, 'arm-r.lower': { rotation: -18 } },
  hold: { 'arm-l.upper': { rotation: -38 }, 'arm-l.lower': { rotation: -50 }, 'arm-r.upper': { rotation: 38 }, 'arm-r.lower': { rotation: 50 } },
  offer: { 'arm-r.upper': { rotation: -78 }, 'arm-r.lower': { rotation: -10 }, body: { rotation: 5 } },
}

export const CONSULTANT_POSES = {
  stand: {},
  'stride-a': BUYER_POSES['stride-a'],
  'stride-b': BUYER_POSES['stride-b'],
  read: { 'arm-f.upper': { rotation: -6 }, 'arm-f.lower': { rotation: -150 }, 'hand-f': { rotation: 150 }, head: { rotation: 9 } },
  reach: { 'arm-f.upper': { rotation: -82 }, 'arm-f.lower': { rotation: -14 } },
  wave: { 'arm-b.upper': { rotation: 150 }, 'arm-b.lower': { rotation: 24 } },
}

/** Every part any pose touches, so moving to a pose also resets the others. */
export function partsIn(poses) {
  const names = new Set()
  Object.values(poses).forEach((p) => Object.keys(p).forEach((k) => names.add(k)))
  return names
}

export { ZERO }
