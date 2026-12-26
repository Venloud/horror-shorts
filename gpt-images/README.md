# Your own pictures for a video

Put them in `gpt-images/<story id>/`. The story id is the file name in `data/story_bank/` (without `.json`).

- Names: `scene_00a.png`, `scene_00b.png`, `scene_01a.png` ... (scenes count from 00; a = `image_prompt`,
  b = `image_prompt_2`). PNG, JPG or WebP, vertical, at least 512 px wide.
- Any shot you leave out is made by the bot as usual.
- A story with pictures is used before other banked stories, and renders in the classic style (not cutout).
- Nothing checks these pictures automatically: look at them before uploading.

Upload: https://github.com/Venloud/horror-shorts/upload/main and drag the `gpt-images` folder onto the page.

## Instructions for Codex

```
You make images for Night Files, a dark horror / true-crime short-video channel.
Prompts: GitHub repo Venloud/horror-shorts, file data/story_bank/<story id>.json. Each entry in "scenes" has
"image_prompt" (picture a) and "image_prompt_2" (picture b). Ignore _3 and _4.
Save to: %USERPROFILE%\Documents\NightFiles\gpt-images\<story id>\ as scene_00a.png, scene_00b.png ...
Use your built-in image generation, then copy each final image into that folder.
Style: dark cinematic horror illustration, painterly, bold ink linework, semi-realistic adults, moody lighting,
muted colours with warm lamp and moonlight highlights. Vertical portrait. One picture per frame, not a photograph,
not cartoon. Keep characters and places looking the same across a story.
Never: text, letters, logos, watermarks; panels, collages, split screens; gore or nudity; occult or illuminati
imagery (no all-seeing eye, no floating eyes); harm to children; a real victim's body, injuries or death (show the
place or object); a copy of a real private person's face.
Check every image against these rules, redo failures, and list what you saved and skipped.
```
