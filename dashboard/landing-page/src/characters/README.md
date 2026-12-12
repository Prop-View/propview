# Character animation workflow

Characters for the Propview site are **hand-authored, layered SVG puppets**
animated with GSAP. One source file per character; scenes pose it, they never
redraw it. That is what keeps a character identical from scene to scene.

## Why SVG + GSAP (and not Rive or Lottie)

Checked 2026-12-01. Rive and Lottie only play files authored in their own
editors (`.riv`, Lottie `.json`), and both editors need an account we don't
have here. GSAP 3.15.1 is already a dependency, and every plugin a rig needs
ships free inside it: **MorphSVG** (expressions), **DrawSVG** (line work),
**MotionPath** (walk/travel paths), **CustomEase / CustomWiggle** (natural
settle). Verified in Chromium: nested joints, morphs and draws all behave.
Add a Rive or Lottie runtime only if someone delivers files from those tools.

## Anatomy of a character file

`characters/<Name>.jsx` exports a component rendering one `<svg>`:

```
<svg viewBox="0 0 400 600" id="agent">            fixed artboard per character
  <g data-part="body">
    <g data-part="leg-l.upper" data-pivot="180 360">  hip joint
      <g data-part="leg-l.lower" data-pivot="180 450">   knee joint (nested = follows hip)
    <g data-part="torso"> …
    <g data-part="arm-r.upper" data-pivot="250 210">   shoulder
      <g data-part="arm-r.lower" data-pivot="262 290">  elbow
        <g data-part="hand-r" data-pivot="268 360">      wrist
    <g data-part="head" data-pivot="200 170">          neck
      <path data-part="mouth" d="…neutral…"/>
      <path data-shape="mouth:smile" d="…" hidden/>    expression targets
      <path data-shape="mouth:talk-a" d="…" hidden/>
      <ellipse data-part="eye-l"/> <ellipse data-part="eye-r"/>
```

Rules:
- **Part names** are `region-side.segment` (`arm-r.lower`, `brow-l`). Left and
  right are the character's own left and right.
- **Pivots** are joint centres in artboard units. Children are nested inside
  their parent group so forward kinematics come for free.
- **Expressions** are hidden `data-shape="feature:name"` paths with roughly the
  same point structure as the live feature. `rig.express('smile')` morphs
  every feature that has a `:smile` target.
- **Transforms go through joints, never the raw element.** `rig.joint('head')`
  returns a state object (`rotation`, `x`, `y`, `scaleX`, `scaleY`) whose
  setters write `rotate(r px py)` to the transform attribute. Do not use GSAP's
  `svgOrigin` on rig parts: it caches the pivot on the element and compounds
  when a rig is rebuilt (StrictMode, responsive re-runs). In testing that tore
  the buyer's limbs off mid-walk. Leaf elements with no pivot (ring waves, an
  eyes group) can still take ordinary GSAP transforms.
- **Poses** live in `poses.js`; `rig.pose(POSES, 'greet')` tweens every joint
  the library touches, resetting the ones the pose omits.
- **Colour** comes only from the Blue Hour tokens (midnight, slate, dusk,
  chalk, lamplight, ember) plus at most two skin and hair tones per
  character, defined once at the top of the file.
- **Line weight** is one stroke width across the whole cast (set it once,
  use `vector-effect: non-scaling-stroke` only for hairline details).

## Scenes

A scene stacks four layers, each animated separately:
`backdrop` (Blue Hour photo or flat SVG architecture) → `mid` (props, furniture)
→ `cast` (characters) → `fg` (framing elements for parallax).
Scene timelines live with the scene and call into the rig. They never set
pivots or touch path data directly.

## Design sheets

`/dev/characters` (dev server only) renders every character in every named
pose and expression from the real components; `node
landing-page/scripts/capture-character-sheet.mjs` screenshots it. Review the sheet before
animating any scene. The sheet always reflects the shipped asset.

## Raster image generation's role

`landing-page/scripts/generate-landing-images.py` makes Blue Hour photography for backdrops,
and can make mood and reference images for a character's look. It **cannot**
produce consistent, layered, riggable characters, so final character art is
always vector. Availability as of 2026-12-01: the Hugging Face FLUX.1-Krea-dev
Space works but its anonymous ZeroGPU quota runs out after a few images (set
`HF_TOKEN` for more). AICreate (`PROVIDER=aicreate`) works with no key and
keeps the prompts it is sent.

## Motion rules (from the installed skills)

- Animate transforms and opacity only; `rig()` uses `svgOrigin`, never layout.
- Under `prefers-reduced-motion`, characters hold a readable key pose: keep
  opacity and expression changes, drop travel and loops.
- Ambient life (float, blink) is CSS so it never fights a scrubbed timeline.
  Anything longer than 5 seconds that plays on its own needs a pause control.
- Test in the browser with Playwright: `scripts/` captures plus the
  `webapp-testing` skill.
