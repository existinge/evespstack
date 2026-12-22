---
name: mobile-webgl-perf
description: Measure and fix WebGL performance for a phone-first page on a mid-range device profile. Use when a 3D or heavily animated page stutters on mobile, when bundle or GPU cost is in question, or before shipping anything with three.js, canvas or shaders to phones.
---

# Mobile WebGL performance profiling

A desktop frame time tells you almost nothing about a mid-range phone. Measure on the profile you ship to, and report the number you measured, not the number you hoped for.

## Procedure

1. **Name the budget before you measure.** For 60fps the frame is 16.7ms; for a phone that is often the realistic target, treat 33ms (30fps) as the floor and 16.7ms as the goal. Write the target down with the device class: CPU throttle (4x is the usual phone stand-in), viewport (a real phone size, not a wide desktop window), and DPR (cap at 2, never 3).

2. **Measure with the page's own clock, not a stopwatch.** Record over at least 300 frames:
   - frame time p50 and p95 (p95 is what the user feels as stutter);
   - dropped frames as a count, not a percentage alone;
   - `renderer.info` — draw calls, triangles, texture count and texture memory;
   - long tasks over 50ms during load and during the first interaction.
   Report p95 beside p50. A good average with a bad p95 is a stuttering page.

3. **Attribute the cost, in this order.** Most phone jank is not the shader:
   - **Bundle and parse** — main-thread parse of the 3D library and any large JSON is often the whole first-second problem. Time it with performance marks around load.
   - **Draw calls** — above ~100 on a phone is a warning; merge geometry and instance repeated objects.
   - **Texture memory** — count bytes, not files. Downscale, use compressed or smaller formats, and never load a 2K texture to draw a 300px card.
   - **Overdraw and shader cost** — translucent layers stacked over each other, full-screen effects, and per-pixel shader work are the usual GPU suspects. Test by removing one layer at a time.
   - **Resolution** — the cheapest real fix is a lower render scale or DPR cap, verified by re-measuring.

4. **Prove each fix changed the number.** One change, one re-measure, same profile, same scene, same duration. If p95 did not move, the change was not the cause. Keep the measurement file.

5. **Define degradation before you need it.** Write the steps in order of least visible loss: cap DPR, reduce shadow or effect quality, drop the least valuable layer, then swap the 3D surface for a static frame. Trigger them from a measured condition (p95 over budget for N frames on a low-memory device), not from a device-name guess.

## Output

```text
Profile: <device class, throttle, viewport, DPR, duration>
Budget: 16.7ms goal / 33ms floor
             p50     p95     dropped   draw calls   texture MB
before
after
```

Then: the ranked causes with the evidence that each is the cause, the one fix per cause, and the degradation ladder with its trigger thresholds. State plainly anything you could not measure (no device, no profiling build) rather than estimating silently.

## Rules

- Never report a speedup from a single run or an unthrottled desktop browser.
- Never blame the GPU before you have ruled out parse, draw calls and texture memory.
- Mobile Safari and mobile Chrome differ; say which one you measured.
- If the honest answer is "this needs a lower render scale on phones", say it, rather than shaving milliseconds off a shader nobody can see.
