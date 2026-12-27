# Night Files draft queue

On main at 00:40 and 15:40 UTC, daily.yml audits Studio receipts and builds at
most one approved review MP4. The GitHub token only reads artifact names.
The render has no provider keys, delivery credentials or publishing step.
Legacy daily, fill, writer and backfill jobs stay locked. Never dispatch
those jobs or pipeline/main.py to test the review queue.

## Stage one new story

1. Validate the script and sources, labels, licenses, continuity and channel
   inventory. Check Studio and the legacy queue for a previous or scheduled
   copy. Commit only reviewed material appropriate for repository storage.
2. Use data/story_bank/<id>.json with a twelve-character lowercase hex ID,
   title, banked_length (full or 40s), hook_overlay and narrated scenes.
   Archive two approved PNGs per scene and catalog them per gpt-images/README.md.
3. In data/review_inputs/<id>/ stage the cleared PCM narration.wav and the
   local narrator's timings.json with duration, scene_times in seconds and
   words (word, scene, start, end). Use the approved final audio mix.
4. Run `python tools/review_queue.py --fingerprint <id>`. Review those exact
   inputs. Put the digest in approval.json in that same input directory.

       {"state":"approved_for_draft","rights_checked":true,"sha256":"<digest>"}

5. Run `python tools/check_native_schedule.py`, `python tools/art_catalog.py audit`
   and `python tools/review_queue.py --dry-run`. Submit the entire set together.
   A missing approval leaves the story out. An invalid approval or altered
   input stops selection. Set state to hold to quarantine a bad handoff.
   Locally, `python tools/review_queue.py --render <key>` uses FFmpeg,
   Pillow, NumPy and requests. Use a fresh output directory per key.
   The local dry run checks repository history. Only the scheduled runner
   also reads live GitHub artifact inventory via --existing.

## Review and close

Each review-<id>-<digest> Actions artifact includes final.mp4, captions,
cover metadata and QA evidence. An active artifact for that ID blocks another
draft, including revised inputs. Archive the result locally and change state
to hold before 14-day artifact expiry to prevent rebuilding. An expired
artifact with active approval can replenish the queue.

Review the decoded draft, captions, rights, sources and audio. Recheck the
actual Studio account, duplicates and slot before native scheduling.
No artifact authorizes publication. After Studio confirms, retire the approval,
add aliases, channel, slot, video ID and MP4 hash to data/native_releases.json,
record the matching native_reserved receipt under data/failed_stories/<id>/status.json
and add one native_studio history entry. Preserve all earlier releases. Use
scheduled until actual publication is verified. Run the audit again.

To pause draft production, set approvals to hold. This preserves monitoring,
native reservations and already scheduled uploads.
