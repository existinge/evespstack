---
name: asset-licence-provenance
description: Prove every asset in a project has a licence that permits its actual use, or block it. Use when adding fonts, icons, textures, HDRIs, images, sounds or model files to a project, when auditing an asset folder for provenance, or before shipping anything sourced from outside the repository.
---

# Asset licence and provenance

An asset with no licence file is not free; it is unknown, and unknown is the same as risky. The test is not "is it on the internet" but "can I show the exact words that let me do this".

## Procedure

1. **Inventory before judging.** List every non-code file that ships: fonts, icons, SVGs, textures, images, audio, video, 3D models, HDRIs, sample data. Group by folder. A file copied into a project is an asset even when it arrived through a package manager.

2. **For each asset, find its four facts.** If any is missing, the asset is unproven:
   - **Source** — the URL or package and version it came from;
   - **Licence name and version** — e.g. SIL OFL 1.1, Apache 2.0, CC BY 4.0, CC0, MIT;
   - **The licence text itself, saved beside the asset** — a link is not a record, because links die;
   - **Date retrieved**, and the author or attribution line the licence requires.

3. **Match the licence to the actual use**, not to a generic "free" claim:
   - **Commercial use** — blocks NC (non-commercial) terms outright.
   - **Modification and embedding** — blocks ND (no derivatives), which includes recolouring, subsetting fonts, or baking a texture into an atlas.
   - **Attribution placement** — the licence may require the credit to be visible, not only in a repo file. Check in-app credits, page footers and about screens.
   - **Share-alike** — SA terms can reach your own derivative assets; flag any that would.
   - **Fonts specifically** — OFL forbids selling the font by itself but allows embedding; the Reserved Font Name rule blocks renaming a subset without changing the name. Subsetting is a modification.
   - **Model or texture sites** — "free" on the site is often a site licence, not an open licence. Quote the exact clause that permits redistribution and modification.

4. **Check the package tree, not just the folder.** A framework or icon set pulled in as a dependency brings its own licence duties. Read its `LICENSE` and any per-file headers; some repos are mixed-licence.

5. **Decide and record one status per asset**: `cleared` (licensed for this exact use, text saved, attribution done), `cleared-with-duty` (usable, but a credit or notice must ship, and name where), `blocked` (NC, ND, unknown, or unreachable terms), `unproven` (missing facts). Only the first two may ship.

## Output

| Asset | Folder | Source | Licence | Use allowed | Attribution | Status |
|---|---|---|---|---|---|---|

Then:

- **Blocked** — each one, with the clause or the missing fact that blocks it, and a licence-clean replacement if you know one.
- **Duties to ship** — the exact attribution text and its required location.
- **Unproven** — what is missing and where to get it.

## Rules

- Never infer a licence from a filename, a folder called `free`, or a search result snippet. Read the terms.
- Never assume a derivative is allowed because the original was.
- An unreachable licence page is `unproven`, not `cleared`.
- Replace, do not launder: if an asset is blocked, find a clean one rather than describing it as fine.
