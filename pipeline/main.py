"""Production video generator: story -> voice -> images -> captions -> render -> QA -> hard production gate -> buffer.

The daily workflow runs this generator and then runs publish.py. Diagnostic visual QA remains report-only, but the
hard production gate rejects invalid/corrupt media or missing provenance before anything reaches the durable buffer.
"""
import argparse
import json
import os
import shutil
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path

from common import CONFIG, ROOT, apply_length, env, load_history, log, opening_line, save_history
import yt_packaging as packaging  # NOT "packaging": that name shadows the pip package transformers needs


def _gh_output(key: str, value) -> None:
    """Hand a value to later workflow steps (build artifacts are named by story id)."""
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{key}={value}\n")


def _video_seconds(video) -> float:
    try:
        from common import media_duration
        return media_duration(video)
    except Exception:  # noqa: BLE001
        return 0.0


HARD_QA = ("one picture", "the finished video shows the same picture", "blurry start")  # never buffered


def fit_duration(story: dict, workdir, narrate, allow_rewrite: bool) -> tuple[dict, dict]:
    """Voice it, then get the narration into config target_seconds: first by voice speed (config voice_speed_range),
    then, if still outside, by asking Gemini to trim/extend by the needed word count (max 2 tries)."""
    from story import resize_story
    from render import narration_window
    lo, hi = narration_window()  # the video's target minus the end card
    smin, smax = CONFIG.get("voice_speed_range", [1.0, 1.2])
    narr = narrate(story, workdir)

    def inside(n: dict) -> bool:
        return lo <= n["duration"] <= hi

    def speed_for(n: dict) -> float:
        want = hi - 1.5 if n["duration"] > hi else lo + 1.5
        return round(max(smin, min(smax, n["speed"] * n["duration"] / want)), 3)

    if inside(narr):
        return story, narr
    # Kokoro's length doesn't scale 1:1 with speed (1.157x only took 67.7s to 61.1s), so re-voice up to 3 times,
    # each time using the speed response measured so far, until it fits or the speed hits its limit.
    first = narr
    for _ in range(3):
        speed = speed_for(narr)
        if narr is not first and first["speed"] != narr["speed"] and first["duration"] != narr["duration"]:
            import math  # duration ~ speed^-k, k measured from the two voicings
            k = -math.log(narr["duration"] / first["duration"]) / math.log(narr["speed"] / first["speed"])
            if 0.2 < k < 2:
                want = hi - 1.5 if narr["duration"] > hi else lo + 1.5
                speed = round(max(smin, min(smax, narr["speed"] * (narr["duration"] / want) ** (1 / k))), 3)
        if abs(speed - narr["speed"]) <= 0.005:
            break  # at the speed limit already
        log(f"Narration {narr['duration']:.1f}s is outside {lo}-{hi}s: re-voicing at speed {speed}")
        narr = narrate(story, workdir, speed=speed)
        if inside(narr):
            return story, narr
    if not allow_rewrite:
        log(f"Exact-words script: keeping it at {narr['duration']:.1f}s (speed {narr['speed']}), no rewrite")
        return story, narr
    for attempt in range(1, 4):
        want = hi - 2.5 if narr["duration"] > hi else lo + 1.5  # aim inside, not at the edge: the writer under-trims
        words = sum(len(s["narration"].split()) for s in story["scenes"])
        want_words = max(60, round(words * want / narr["duration"]))
        log(f"Still {narr['duration']:.1f}s: asking for {want_words} words instead of {words} ({attempt}/3)")
        try:
            story = resize_story(story, env("GEMINI_API_KEY"), want_words)
        except Exception as e:  # noqa: BLE001
            from story import ApiBusy
            if isinstance(e, ApiBusy):
                # Writer outage, not a story problem. Rendering the untightened script wastes ~25 min on a video the
                # production gate rejects (Kappa, Nov 24: 148 words, 60.4 s for the 36-44 s cut). The story is
                # checkpointed, ApiBusy is not counted as a failed attempt, so the next run resizes it again.
                log(f"Resize failed: every writer busy; stopping before the render ({str(e)[:120]})")
                raise
            log(f"Resize failed ({str(e)[:150]}): keeping the current script")
            break
        narr = narrate(story, workdir, speed=narr["speed"])
        if inside(narr):
            break
        speed = speed_for(narr)
        if abs(speed - narr["speed"]) > 0.005:
            narr = narrate(story, workdir, speed=speed)
            if inside(narr):
                break
    if not inside(narr):
        log(f"Narration is {narr['duration']:.1f}s after all tries; the QA gate will decide")
    return story, narr


def write_summary(workdir: Path, story: dict, video: Path, problems: list[str]) -> None:
    """summary.txt next to final.mp4 (build artifact): mode, duration, visual sources, QA, fallbacks."""
    try:
        from common import media_duration
        cut = story.get("cutout") or {}
        vs = story.get("_visual_sources") or {}
        lines = [f"story: {story.get('title')} ({story.get('story_id')}, mode {story.get('mode')})",
                 f"render style: {story.get('render_style', 'classic')}  visual mode: {story.get('visual_mode')}",
                 f"duration: {media_duration(video):.1f}s",
                 "QA gate: " + ("PASSED" if not problems else "FAILED: " + "; ".join(problems))]
        if story.get("render_style") == "cutout":
            lines += [f"cutout shots: {cut.get('counts')}", f"Cloudflare images: {cut.get('cloudflare_images')}",
                      f"characters / poses: {cut.get('poses')}", f"plates: {cut.get('plates')}",
                      "cutout fallbacks: " + ("; ".join(cut.get("fallbacks") or []) or "none")]
        else:
            lines.append(f"visual sources: {vs.get('reused', 0)} reused, {vs.get('archive_stock', 0)} archive/stock, "
                         f"{vs.get('ai', 0)} AI")
        if story.get("_cutout_error"):
            lines.append(f"CUTOUT FAILED, rendered classic instead: {story['_cutout_error']}")
        lines.append(f"visuals: {story.get('_visuals')}")
        lines.append(f"research sources: {[s.get('domain') for s in story.get('sources') or []]}")
        if story.get("remake_of"):
            lines.append(f"remake of: {story['remake_of']} (angle: {story.get('remake_angle', '')[:120]})")
        (workdir / "summary.txt").write_text("\n".join(lines) + "\n")
        log("summary.txt: " + " | ".join(lines[:4]))
    except Exception as e:  # noqa: BLE001
        log(f"summary.txt failed ({e})")


def main() -> int:
    # Production-only builder: every invocation creates a real buffered video.
    testing = False

    import buffer
    import checkpoint
    import cutout
    import images
    import media
    from captions import build_ass
    from notify import caption_text, notify
    from render import pick_visual_mode, qa_gate, render
    from story import mark_true_story, strip_meta, write_story
    from voice import narrate

    prefix = ""
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d_%H%M")
    workdir = ROOT / "output" / stamp
    workdir.mkdir(parents=True, exist_ok=True)
    from artifacts import RunManifest
    from provider_registry import snapshot as provider_snapshot
    manifest = RunManifest(workdir)
    manifest.provider_snapshot(provider_snapshot())
    from common import sync_shared_state
    sync_shared_state()  # a run from another branch (fixing-it) still reads + writes main's history / ledgers
    history = load_history()
    story: dict = {"title": "(no story yet)"}
    stage = "preflight"

    try:
        # Resume first, always: a retry by id, else the unfinished checkpoint, before any new story is picked.
        resumed = None
        if not testing:
            retry_id = (os.environ.get("RETRY_STORY_ID") or "").strip()
            if retry_id:
                checkpoint.retry(retry_id)
            resumed = checkpoint.resume(history, buffer.story_ids())
        from native_release import require_automatic
        import explainer
        log(f"fresh_images: {'ON' if explainer.fresh_images() else 'OFF'} (buffer_fill.yml checkbox -> FRESH_IMAGES)")
        import owner_images
        # Only defer the quota probe when local handoffs could satisfy this run.
        deferred = not testing and any(owner_images.FOLDER.glob("*/scene_*"))
        problem = None if deferred else images.preflight()
        if problem:
            raise RuntimeError(problem)
        if not deferred and (os.environ.get("RENDER_STYLE") or "").strip().lower() == "cutout":
            # cutout draws everything on Cloudflare: check before spending Gemini + voice on a story
            import cf_budget
            need = int(CONFIG.get("cutout_hard_max_images", 20)) * cf_budget.IMAGE_NEURONS
            cf_out = images.cloudflare_has_quota() is False
            if testing and (cf_out or cf_budget.test_room() < need):
                why = ("Cloudflare's daily limit is used up" if cf_out else
                       f"it needs ~{need:.0f} neurons and tests have {cf_budget.test_room():.0f} left today")
                defer_test(workdir, why)
                return 0
            if cf_out:
                raise RuntimeError("Cutout render was forced but Cloudflare's daily limit is used up (resets 00:00 UTC)")

        story, reused = None, False
        if testing and not images.test_cloudflare_images():  # zero-config test: the last built story + images
            story = images.cached_story()
            if story:
                reused = True
                log(f"Test: reused story {story.get('story_id') or checkpoint.story_id(story)} "
                    f"('{story.get('title')}'); tick fresh_images for a new story + images")
            else:
                os.environ["TEST_FRESH"] = "true"  # nothing cached yet: a new story with real images
                log("Test: nothing cached yet, writing a new story with fresh images")
        elif not testing:
            story = resumed
        if story is None:
            stage = "story"
            manifest.stage("story", "started")
            from series_rotation import select_approved_story
            story = select_approved_story(history, CONFIG)
            if story is not None:
                log(f"Owner-approved trilogy {story.get('series_id')} episode {story.get('series_episode')} selected")
            elif not testing:  # written ahead by strong writers only (story_bank.yml); a banked story has no
                import story_bank  # series_id (KeyError crashed both daily runs on 2026-11-25)
                ids = buffer.story_ids()
                story = story_bank.inbox_script(history, ids) or story_bank.take(history, ids)
            if story is None:
                story = write_story(history)
            require_automatic(story)
            manifest.stage("story", "complete", writer=story.get("writer") or story.get("model"))
            if not testing:
                checkpoint.start(story)
        img_dir = workdir / "images" if testing else checkpoint.IMAGES
        require_automatic(story)
        owned = owner_images.place(story, img_dir)
        supplied = owner_images.complete_rows(story, img_dir) if owned else None
        if supplied:
            story["_complete_owner_set"] = True
        else:
            story.pop("_complete_owner_set", None)
        if deferred and not supplied:
            problem = images.preflight()
            if problem:
                raise RuntimeError(problem)
        stage = "adapt"
        if supplied and story.get("banked_length"):
            length = apply_length(story, variant=story["banked_length"])
        else:
            length = apply_length(story)
        log(f"Length: {length} ({CONFIG['target_seconds'][0]}-{CONFIG['target_seconds'][1]} s video)")
        use_explainer = explainer.style_for(story) == "explainer"
        if use_explainer and not supplied and not story.get("explainer_adapted"):  # second-person rewrite, before voicing
            story = explainer.adapt(story)
            if not testing:
                checkpoint.save_story(story)
        if strip_meta(story) and not testing:  # planning notes spoken aloud ("After watching, the viewer...")
            checkpoint.save_story(story)
        if not reused and not supplied:  # creature on screen (legends), real subjects for the hook + twist, no filler shots
            if CONFIG.get("story_bible", True):
                import story_bible
                story_bible.build(story)
                log(story_bible.summary(story))
            import shot_rules
            if not story.get("_shot_rules_done"):  # once per story: a resume never rewrites prompts (= redraws)
                shot_rules.apply(story)  # the explainer's story pictures come from these shots too
                story["_shot_rules_done"] = True
            if not testing:
                checkpoint.save_story(story)
            manifest.stage("story_bible", "complete" if CONFIG.get("story_bible", True) else "skipped")
            manifest.stage("shot_rules", "complete")
        # Until it's posted, a video is known by its story id (the post number is given by publish.py).
        story["story_id"] = story.get("story_id") or checkpoint.story_id(story)
        if CONFIG.get("restrained_stills"):
            story["visual_mode"] = "classic"
        elif not story.get("visual_mode"):  # A/B test: classic -> fast -> analog (kept on a checkpoint resume)
            story["visual_mode"] = pick_visual_mode(history)
            if not testing:
                checkpoint.save_story(story)
        _gh_output("story_id", story["story_id"])
        log(f"Story {story['story_id']}: '{story['title']}' (mode {story.get('mode')}, "
            f"source {story.get('source') or story.get('case') or 'rotation'}, true story: {bool(story.get('true_story'))}, "
            f"written by {story.get('writer') or story.get('model')}, visual mode {story.get('visual_mode')})")
        (workdir / "story.json").write_text(json.dumps(story, indent=2, ensure_ascii=False), encoding="utf-8")

        if not story.get("narrator_voice"):
            story["_previous_narrator_voice"] = next(
                (item.get("narrator_voice") for item in reversed(history)
                 if item.get("narrator_voice")), "")
        stage = "narration"
        narration = None if testing else checkpoint.load_narration(story, workdir)
        if narration is not None:
            from render import narration_window
            lo, hi = narration_window()
            if not lo <= narration["duration"] <= hi:  # voiced for another length (e.g. before the short cut)
                log(f"Checkpoint narration is {narration['duration']:.1f}s, outside {lo}-{hi}s: fitting it again")
                narration = None
        if narration is None:
            before = json.dumps(story.get("scenes"))
            story, narration = fit_duration(story, workdir, narrate,
                                            allow_rewrite=not supplied and story.get("mode") != "inbox-script")
            if json.dumps(story.get("scenes")) != before:  # resized: re-check the TRUE STORY line
                mark_true_story(story)
            if not testing:
                checkpoint.save_story(story)
                checkpoint.save_narration(story, narration)

        # The original critic runs before explainer.adapt() and fit_duration(), both
        # of which may rewrite narration. Gate the ACTUAL voiced script before media spend.
        if story.get("mode") != "inbox-script":
            import story as story_mod
            try:
                story = (story_mod.final_script_gate(story, "", advisory=False) if supplied
                         else story_mod.final_script_gate(story, env("GEMINI_API_KEY")))
            except story_mod.StoryDiscarded as gate_error:
                if supplied:
                    raise  # preserve correspondence with the supplied images
                # a demonstrable serious problem in the final narration: ONE targeted revision, re-voice, check again
                # (the story is never rewritten in a loop; a second failure counts as a failed attempt)
                log(f"Final narration blocked ({gate_error}); one targeted revision before giving up")
                kind = story_mod.writing_kind(story)
                revised = story_mod.targeted_revision(story, env("GEMINI_API_KEY"), kind,
                                                      story_mod.GENRE_RULES[kind], source=story.get("_fact_source"),
                                                      force=True)
                if revised is story:
                    raise
                story = revised
                mark_true_story(story)
                story, narration = fit_duration(story, workdir, narrate, allow_rewrite=False)
                story = story_mod.final_script_gate(story, env("GEMINI_API_KEY"))
                if not testing:
                    checkpoint.save_narration(story, narration)
            if not testing:
                checkpoint.save_story(story)
        else:
            log("Owner's exact-word script: no AI story rewrites or editorial gate")
        log(f"Final narration: {narration['duration']:.1f}s at speed {narration.get('speed')}")
        import set_builder  # owner request 2026-11-24: layered sets + a focal point per shot, before any picture
        if not supplied and not story.get("set_builder"):  # visuals only: the narration (even an owner's exact words) is untouched
            story = set_builder.build(story)
            if not testing:
                checkpoint.save_story(story)
        video, imgs = None, None
        if use_explainer:  # story pictures + explanatory graphics + rare approved-host reactions (explainer.py)
            try:
                stage = "explainer"
                manifest.stage("render", "started")
                video = explainer.build(story, narration, img_dir, workdir)
                manifest.stage("render", "complete")
                ass = None  # captions are drawn into the frames
            except images.ImageQuotaWait:
                raise  # Cloudflare out: the story waits for the quota (no classic substitute, not a failed attempt)
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                story["_explainer_error"] = f"{type(e).__name__}: {str(e)[:300]}"
                if explainer.forced():
                    raise RuntimeError(f"Explainer render was forced but failed: {story['_explainer_error']}")
                log(f"Explainer render failed ({story['_explainer_error']}); rendering this video classic")
                story["render_style"] = "classic"
                video = None
        if video is None:
            imgs = None
            if not owned and cutout.style_for(story) == "cutout":  # EXPERIMENTAL: pose-set characters on background plates
                try:
                    if story.get("visual_mode") == "fast":
                        story["visual_mode"] = "classic"  # fast mode's crops would cut the characters apart
                    imgs = cutout.build(story, img_dir, workdir)
                    # Rejected plates/inserts leave one picture on screen too long, and the QA gate then blocks
                    # the finished video (daily runs 2026-12-06..13): check the planned shots before rendering.
                    from render import planned_picture_problems
                    repeats = planned_picture_problems(imgs, narration)
                    if repeats:
                        raise RuntimeError("; ".join(repeats))
                except Exception as e:  # noqa: BLE001
                    traceback.print_exc()
                    story["_cutout_error"] = f"{type(e).__name__}: {str(e)[:300]}"
                    if not deferred and (os.environ.get("RENDER_STYLE") or "").strip().lower() == "cutout":
                        # a FORCED cutout run (test build input) never ships a classic video in its place
                        raise RuntimeError(f"Cutout render was forced but failed in cutout.build: {story['_cutout_error']}")
                    log(f"Cutout mode failed ({story['_cutout_error']}); rendering this video classic")
                    story.pop("cutout", None)
                    imgs = None
            if imgs is None and reused:  # test build: the cached images belong to this very story
                story["render_style"] = "classic"
                img_dir.mkdir(parents=True, exist_ok=True)
                imgs = images._cached_images(story, img_dir)
            if imgs is None:
                story["render_style"] = "classic"
                if testing and images.test_cloudflare_images() and not images._STATE["cf_out"]:
                    import cf_budget  # tests may use 35% of the day's neurons; the rest is production's
                    need = len(story["scenes"]) * int(CONFIG.get("shots_per_scene", 2)) * cf_budget.IMAGE_NEURONS
                    if cf_budget.test_room() < need:
                        images._STATE["cf_out"] = True
                        log(f"Test cap: this video needs ~{need:.0f} neurons, tests have {cf_budget.test_room():.0f} "
                            f"left ({cf_budget.line()}): no Cloudflare, real media + library + local gap fillers only")
                import library
                manifest.stage("visual_sources", "started")
                imgs = supplied
                if not imgs:
                    library.fill_shots(story, img_dir, history)
                    media.fill_shots(story, img_dir, history)
                    imgs = images.generate_images(story, img_dir)
                manifest.stage("visual_sources", "complete", summary=library.summary(img_dir))
                vs = library.summary(img_dir)
                story["_visual_sources"] = vs
                log(f"Visual sources: {vs['reused']} reused, {vs['archive_stock']} archive/stock, "
                    f"{vs.get('owner', 0)} supplied, {vs['ai']} AI")
                if images._STATE["cf_out"]:
                    story["_low_quota"] = True
                    log(f"Low-quota build: {vs['reused'] + vs['archive_stock']} real, {vs['ai']} AI")
            from render import END_CARD_DELAY, tail_for
            ass = build_ass(narration["words"], story.get("hook_overlay", ""),
                            narration["duration"] + tail_for(narration["duration"]), workdir / "captions.ass",
                            end_start=narration["duration"] + END_CARD_DELAY,
                            badge="TRUE STORY" if story.get("true_story") else None)
            manifest.stage("render", "started")
            video = render(story, imgs, narration, ass, workdir)
            manifest.artifact(video, "rendered-video-no-music")
            manifest.stage("render", "complete")

        # Music is a separate post-render layer. The visual/narration render
        # can be reused if a soundtrack is ever rejected.
        stage = "music"
        from background_music import add_background_music
        manifest.stage("background_music", "started")
        video = add_background_music(video, workdir, story)
        manifest.stage("background_music", "complete",
                       music_source=story.get("music_source"),
                       music_file=story.get("music_file"))
        # Night Files only: the grayscale story cover is the very first video image for cover_seconds (<= 1 s),
        # then a hard cut into the story; original audio and overall runtime unchanged.
        # Place it AFTER all render styles and music, BEFORE QA and buffering.
        stage = "opening_cover"
        from cover_frame import COVER_SECONDS, make_cover, insert_cover
        manifest.stage("opening_cover", "started")
        cover = make_cover(story, workdir, img_dir, video)
        video = insert_cover(video, workdir, workdir / cover["cover_image"])
        story["opening_cover"] = cover
        manifest.artifact(workdir / cover["cover_image"], "opening-cover-image")
        manifest.artifact(workdir / cover["thumbnail_candidate"], "thumbnail-candidate")
        manifest.artifact(workdir / "cover_meta.json", "cover-metadata")
        manifest.stage("opening_cover", "complete", source=cover["source"],
                       thumbnail=cover["thumbnail_candidate"], duration_s=COVER_SECONDS)
        try:  # effect sounds fetched from Freesound (CC0) in this run: next to the video, with their licences
            import get_sfx
            for name in get_sfx.DOWNLOADED:
                (workdir / "sfx_new").mkdir(exist_ok=True)
                for ext in (".mp3", ".license.json"):
                    shutil.copy(ROOT / "assets" / "sfx" / f"{name}{ext}", workdir / "sfx_new" / f"{name}{ext}")
        except Exception as e:  # noqa: BLE001
            log(f"New SFX not copied for review ({e})")
        manifest.artifact(video, "final-video")
        if story.get("render_style") == "cutout":  # review sheet for the owner (artifact)
            try:
                cutout.contact_sheet(video, workdir / "contact_sheet.png")
            except Exception as e:  # noqa: BLE001
                log(f"Contact sheet failed ({e})")
        (workdir / "story.json").write_text(json.dumps(story, indent=2, ensure_ascii=False), encoding="utf-8")  # + media_assets
        if CONFIG.get("packaging", True):  # curiosity title + hook description + validated tags (packaging.py)
            packaging.package(story, use_llm=not supplied)
            caption = packaging.tiktok_caption(story)
        else:
            caption = caption_text(story)
        _short_credit, visual_credits = media.credits(story.get("media_assets") or [])
        (workdir / "caption.txt").write_text(caption + "\n\nPIN: " + story.get("pinned_comment", ""))

        stage = "qa"
        problems = qa_gate(video, ass, narration, story)
        if story.get("render_style") == "explainer":  # captions are burned into the frames, not an .ass file
            problems = [p for p in problems if not p.startswith("captions:")]
        manifest.stage("qa", "complete" if not problems else "report", problems=problems)
        write_summary(workdir, story, video, problems)
        # HARD block (owner, Oct 5; the #28 frozen-gavel bug): a frozen / one-image video or a blurry start never
        # enters the buffer. Every other QA problem is report-only.
        hard = [p for p in problems if p.startswith(HARD_QA)]
        if hard:
            reason = "; ".join(hard)
            log(f"QA gate HARD FAIL: {reason}")
            if story.get("_low_quota"):
                # a low-quota video that isn't good enough: wait for the quota (not counted against the story);
                # SD-Turbo gap fillers are dropped so Cloudflare redraws those shots next time
                for tag, prov in (story.get("_shot_provider") or {}).items():
                    if prov == "local_sd":
                        (img_dir / f"scene_{tag}.png").unlink(missing_ok=True)
                try:
                    images._quota_stop(f"low-quota build failed the QA gate ({reason}); the story is kept and "
                                       "the next build (with Cloudflare) continues it.")
                except images.ImageQuotaWait:
                    pass
                return 0
            if any(p.startswith("duration") for p in hard):
                checkpoint.drop_narration()
            if not checkpoint.failed_attempt(story, "qa", f"QA gate: {reason}"):
                notify(story, None, error=f"QA gate failed, not added to the buffer (next run resumes it): {reason}")
            return 0  # alert sent; exit 0 so the workflow still saves history + checkpoint
        if problems:  # report-only problems: the video is still buffered and posted
            reason = "; ".join(problems)
            log(f"QA gate REPORT ONLY: {reason}")
            try:
                notify(story, None, error=f"QA report only: {reason}")
            except Exception as e:
                log(f"QA report alert failed ({e})")

        meta = workdir / "caption.json"
        meta.write_text(json.dumps({
            "stamp": stamp, "story_id": story["story_id"], "title": story["title"], "caption_text": caption,
            "series_id": story.get("series_id"), "series_episode": story.get("series_episode"),
            "pinned_comment": story.get("pinned_comment", ""), "mode": story.get("mode", "fiction"),
            "case": story.get("case"), "source": story.get("source"), "subgenre": story.get("subgenre", ""),
            "premise": story.get("premise", ""), "opening": opening_line(story),
            "hashtags": story.get("hashtags", []),
            **({"yt_title": story["packaging"]["yt_title"], "yt_tags": story["packaging"]["yt_tags"],
                "yt_description": packaging.youtube_description(story)} if story.get("packaging") else {}),
            "true_story": bool(story.get("true_story")), "seconds": round(_video_seconds(video), 1),
            "narration_seconds": round(narration["duration"], 1),
            "hook_style": story.get("hook_style"),  # owner experiment 2026-11-24: which opener this video tested
            "length_variant": length,  # publish.py re-checks the video against this length window
            "narrator_voice": story.get("narrator_voice") or narration.get("voice"),
            "visual_credits": visual_credits, "visual_mode": story.get("visual_mode"),
            "render_style": story.get("render_style", "classic"),
            "opening_cover": {
                "duration_seconds": COVER_SECONDS,
                "cover_timestamp_ms": int(COVER_SECONDS * 500),  # the middle of the cover frame (TikTok direct post)
                "source": cover.get("source"),
                "cover_image": "cover_main.png", "thumbnail_candidate": "cover_thumb.jpg",
                "monochrome": True, "illustration_not_archival_evidence":
                    bool(cover.get("illustration_not_archival_evidence")),
            },
            "provenance": {
                "media_assets": story.get("media_assets") or [],
                "visual_sources": story.get("_visual_sources") or {},
                "rights_policy": "external-media-requires-source-url-and-license",
            },
        }, indent=2, ensure_ascii=False))

        # Hard production boundary: only a real, fully decodable final MP4 with
        # provenance evidence may enter the durable FIFO buffer.
        from production_gate import gate_final_video, write_gate_report
        stage = "production_gate"
        gate_evidence = gate_final_video(video, story, meta)
        gate_report = write_gate_report(workdir, gate_evidence)
        manifest.artifact(gate_report, "production-gate")
        manifest.stage("production_gate", "complete", evidence=gate_evidence)

        if os.environ.get("RENDER_STYLE", "").lower() == "explainer" and story.get("render_style") != "explainer":
            raise RuntimeError("Refusing to buffer a video that did not use the required explainer style")
        stage = "buffer"
        require_automatic(story)
        buffer.add(stamp, video, meta)
        manifest.artifact(meta, "caption")
        manifest.artifact(workdir / "story.json", "story")
        manifest.stage("buffer", "complete", buffer_count=buffer.count())
        manifest.finish("success")
        if story.get("render_style", "classic") in ("classic", "explainer"):  # QA-passed pictures -> library
            import library
            library.record_video(story, img_dir)
        # Used as soon as the video is safely in the buffer, so it can never be made twice.
        for sk in story.pop("_skipped", []):
            history.append({"date": stamp, **sk})
        history.append({
            "date": stamp,
            "story_id": story.get("story_id"),
            "series_id": story.get("series_id"), "series_episode": story.get("series_episode"),
            "title": story["title"],
            "premise": story.get("premise", ""),
            "subgenre": story.get("subgenre", ""),
            "mode": story.get("mode", "fiction"),
            "true_story": bool(story.get("true_story")),
            "case": story.get("case"),
            "source": story.get("source"),
            "prompt_file": story.get("prompt_file"),
            "setting": story.get("setting"),
            "threat": story.get("threat"),
            "twist": story.get("twist"),
            "score": story.get("score"),
            "seconds": round(narration["duration"], 1),
            "hook_style": story.get("hook_style"),  # owner experiment 2026-11-24: which opener this video tested
            "length_variant": length,  # owner experiment 2026-11-23: "40s" cut on YouTube + TikTok, or "full"
            "video_seconds": round(_video_seconds(video), 1),
            "voice_speed": narration.get("speed"),
            "narrator_voice": story.get("narrator_voice") or narration.get("voice"),
            "writer": story.get("writer") or story.get("model"),  # which provider wrote it (gemini / groq)
            "media_ids": [a["id"] for a in story.get("media_assets") or []],
            "visual_mode": story.get("visual_mode"),  # A/B test: classic / fast / analog
            "render_style": story.get("render_style", "classic"),  # classic / cutout (experimental)
            "set_builder": story.get("set_builder"),
            "cast_builder": story.get("cast_builder"),  # step 2: "<n> cast" placed in shots with one locked look  # owner request 2026-11-24: "<n> sets" or "off"
            "story_shape": story.get("story_shape"),  # fiction shape rotation
            "research_sources": [x.get("domain") or x.get("url") for x in story.get("sources") or []],
            "visual_sources": story.get("_visual_sources"),  # reused / archive+stock / AI shots
            "low_quota": bool(story.get("_low_quota")),  # built with Cloudflare out (real media + gap fillers)
            "remake_of": story.get("remake_of"),  # inbox REMAKE: the old video's title
            "remake_angle": story.get("remake_angle"),
            "critic_score": story.get("critic_score"),
            "visuals": story.get("_visuals"),  # distinct pictures + the longest one on screen
            "yt_title": (story.get("packaging") or {}).get("yt_title"),  # packaging, for tag/title analytics
            "hashtags": story.get("hashtags"),
            "yt_tags": (story.get("packaging") or {}).get("yt_tags"),
            "opening": opening_line(story),  # repeat guard: no reused opening line
            "music_file": story.get("music_file"),
            "buffered": stamp,
            "tiktok": None,  # filled in by publish.py when it's posted
        })
        save_history(history)
        if imgs is not None:  # classic / cutout pictures (the explainer has its own plates)
            images.save_cache(story, imgs)
        checkpoint.finish(story)
        (ROOT / ".built").write_text(stamp)  # tells build.yml to save the image cache
        if story.get("render_style") == "explainer":  # Hollywood learns from every finished video (never raises)
            import hollywood
            hollywood.learn(story, stamp)
        # Optional AutoClip repurposing runs only when explicitly enabled and never blocks production.
        if CONFIG.get("autoclip", {}).get("enabled"):
            try:
                import autoclip_adapter
                autoclip_adapter.run(story, video, narration.get("words") or [], workdir / "autoclip")
            except Exception as e:  # noqa: BLE001
                log(f"AUTOCLIP: non-fatal integration error ({type(e).__name__}: {str(e)[:240]})")
        log(f"Done: '{story['title']}' is in the buffer.")
        if os.environ.get("MAKEUP_POSTS") == "1":  # buffer_fill.yml: make up a slot that found the buffer empty
            try:
                import publish
                publish.post_missed_slot()
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                log(f"Make-up post failed ({e}); the video stays in the buffer for the next slot")
        return 0
    except Exception as e:  # noqa: BLE001
        manifest.stage("run", "failed", error=f"{type(e).__name__}: {str(e)[:400]}")
        manifest.finish("failed")
        traceback.print_exc()
        if testing:
            notify(story, None, error=f"{type(e).__name__}: {e}", prefix=prefix)
            return 1
        from story import ApiBusy, StoryDiscarded
        replace = isinstance(e, StoryDiscarded) and stage == "narration" and not os.environ.get("NF_REPLACEMENT_STORY")
        if isinstance(e, (images.ImageQuotaWait, ApiBusy)) or stage == "preflight":
            log(f"Not counted as a failed attempt of the story ({type(e).__name__} at {stage}): it resumes next run")
        elif replace and checkpoint.failed_attempt(story, stage, f"{type(e).__name__}: {e}", park_now=True):
            # The voiced script failed the final gate AND its one targeted revision. The next run would re-check the
            # same kept narration and fail again (Dover Demon cost three slots, Nov 19-20), so it is parked now
            # (retry_story_id still brings it back) and ONE new story is written in this run instead of a missed slot.
            os.environ["NF_REPLACEMENT_STORY"] = "1"
            log("Writing one replacement story in this run (the parked story stays retryable)")
            if datetime.now(timezone.utc).strftime("%Y-%m-%d_%H%M") == stamp:  # its own output/<stamp> folder
                import time
                time.sleep(61 - datetime.now(timezone.utc).second)
            return main()
        elif checkpoint.failed_attempt(story, stage, f"{type(e).__name__}: {e}"):
            return 1
        # Quiet failure: the checkpoint is kept and the next build (every 3 h) continues from it.
        # Only alert if nothing is waiting to be posted.
        try:
            waiting = buffer.count()
        except Exception as be:  # noqa: BLE001
            log(f"Could not check the buffer ({be})")
            waiting = 0
        if waiting == 0:
            notify(story, None, error=f"Buffer is EMPTY and the build failed. {type(e).__name__}: {e}")
            return 1
        log(f"Build failed, but {waiting} video(s) are still in the buffer: trying again next time, no alert.")
        return 0


def defer_test(workdir: Path, why: str) -> None:
    """A forced cutout test that doesn't fit today's Cloudflare test share: hand its inputs to deferred_test.yml
    (build.yml commits output/*/deferred_test.json to data/), which starts it right after 00:00 UTC."""
    inputs = {"test": "true", "fresh_images": os.environ.get("TEST_FRESH") or "false",
              "render_style": os.environ.get("RENDER_STYLE") or "", "visual_mode": os.environ.get("VISUAL_MODE") or "",
              "inbox_file": os.environ.get("INBOX_FILE") or ""}
    (workdir / "deferred_test.json").write_text(json.dumps({k: v for k, v in inputs.items() if v}, indent=1))
    log(f"Cutout test deferred: {why}. It starts automatically right after 00:00 UTC (deferred_test.yml).")
    try:
        from notify import notify_text
        notify_text("[TEST] Night Files: cutout test deferred",
                    f"{why}. It starts automatically right after 00:00 UTC (8 PM New York).")
    except Exception as e:  # noqa: BLE001
        log(f"Deferral alert not sent ({e})")


if __name__ == "__main__":
    code = main()
    try:
        import checkpoint
        checkpoint.branch_handoff()  # a branch run's unfinished story stays reachable from main
    except Exception as e:  # noqa: BLE001
        log(f"Checkpoint branch handoff skipped ({e})")
    sys.exit(code)
