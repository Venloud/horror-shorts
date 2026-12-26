# Your own pictures for a video

Put them in `gpt-images/<story id>/`. The story id is the file name in `data/story_bank/` (without `.json`).

- Names: `scene_00a.png`, `scene_00b.png`, `scene_01a.png` ... (scenes count from 00; a = `image_prompt`,
  b = `image_prompt_2`). PNG, JPG or WebP, vertical, at least 512 px wide.
## Search before generating

Run from the repository root with Python 3. These examples use a hypothetical target ID.

    python tools/art_catalog.py find 0123456789ab "snow fog" --view wide --setting forest
    python tools/art_catalog.py find 0123456789ab "kitchen recorder"
    python tools/art_catalog.py audit

All query words must occur as whole words in positive descriptive fields or tags.
Optional --era, --style, --view, --setting, --mood, --subject and --characters require exact values.
Use concrete details. A missing result exits nonzero. An integrity error requires investigation.
Never relax an essential detail to fill a slot.

Only the source story can retrieve story-specific art. Other stories see only reviewed,
character-free backgrounds. Results are suggestions, never assignments. Inspect the source
PNG against the shot and adjacent frames for location, era, light, perspective, props,
wardrobe, aspect ratio and repeated imagery. Never represent an illustration as evidence.
If appropriate, record the source path, SHA-256 and intended slot in the local handoff,
then copy into an empty local staging slot after internal visual review. Preserve the original.
Otherwise leave the shot missing for Image Studio. No automatic provider fallback or publication.

## Archive after review

Keep drafts outside this repo. Commit each complete approved PNG set alongside its matching
story JSON and catalog.json entries. Use the relative key <story id>/scene_00a.png etc.
Copy the structure of an existing entry. Describe what is visible, including viewpoint,
style, mood, setting and era. Add tags for useful synonyms and write specific continuity
restrictions. Default scope to story. Only explicitly reviewed neutral scenery with
characters set to none can have background scope. Record the original file hash using
Get-FileHash -Algorithm SHA256 in PowerShell, in lowercase. Do not overwrite approved art.
Run audit and visually verify every shot. CI checks coverage and hashes independently of rendering.

## Instructions for Codex

```
You make images for Night Files, a dark horror / true-crime short-video channel.
Prompts: GitHub repo Venloud/horror-shorts, file data/story_bank/<story id>.json. Each entry in "scenes" has
"image_prompt" (picture a) and "image_prompt_2" (picture b). Ignore _3 and _4.
Save to: %USERPROFILE%\Documents\NightFiles\gpt-images\<story id>\ as scene_00a.png, scene_00b.png ...
Search the catalog first. Use built-in generation for missing shots only. Stage reviewed images locally.
Style: dark cinematic horror illustration, painterly, bold ink linework, semi-realistic adults, moody lighting,
muted colours with warm lamp and moonlight highlights. Vertical portrait. One picture per frame, not a photograph,
not cartoon. Keep characters and places looking the same across a story.
Never: text, letters, logos, watermarks; panels, collages, split screens; gore or nudity; occult or illuminati
imagery (no all-seeing eye, no floating eyes); harm to children; a real victim's body, injuries or death (show the
place or object); a copy of a real private person's face.
Check every image against these rules, redo failures, and list what you saved and skipped.
```
