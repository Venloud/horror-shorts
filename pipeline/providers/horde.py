"""AI Horde (aihorde.net): free, community-run Stable Diffusion / FLUX workers. Owner request 2026-11-30.

No key needed (anonymous key "0000000000"; set AI_HORDE_API_KEY for a registered key and better priority).
Asynchronous: submit, poll /check until done, then read /status. Slow when the queue is busy, so every call has a
time limit; the broker treats a timeout as "Horde out for this run". NSFW is disabled and censored at the source.
Output license: the chosen model's (CreativeML OpenRAIL / FLUX.1-schnell Apache-2.0), commercial use allowed.
"""
from __future__ import annotations

import os
import time

import requests

API = "https://aihorde.net/api/v2"
AGENT = "night-files-bot:1.0:github.com/Venloud"
MODELS = ["AlbedoBase XL (SDXL)", "AlbedoBase XL 3.1", "Juggernaut XL", "Flux.1-Schnell fp8 (Compact)"]


def generate_image(prompt: str, seed: int, width: int = 576, height: int = 1024, steps: int = 8,
                   negative: str = "", timeout: float = 300.0, models: list[str] | None = None) -> bytes:
    key = os.environ.get("AI_HORDE_API_KEY") or "0000000000"
    head = {"apikey": key, "Client-Agent": AGENT}
    text = f"{prompt} ### {negative}" if negative else prompt
    body = {"prompt": text[:1000], "nsfw": False, "censor_nsfw": True, "r2": True, "shared": False,
            "trusted_workers": False, "models": models or MODELS,
            "params": {"width": width // 64 * 64, "height": height // 64 * 64, "steps": steps, "n": 1,
                       "seed": str(seed), "sampler_name": "k_euler_a", "cfg_scale": 6.0, "karras": True}}
    r = requests.post(f"{API}/generate/async", json=body, headers=head, timeout=30)
    if r.status_code >= 400:
        raise RuntimeError(f"AI Horde submit HTTP {r.status_code}: {r.text[:200]}")
    job = r.json()["id"]
    t0 = time.time()
    try:
        while True:
            c = requests.get(f"{API}/generate/check/{job}", headers=head, timeout=30).json()
            if c.get("faulted") or not c.get("is_possible", True):
                raise RuntimeError(f"AI Horde job not possible/faulted: {c}")
            if c.get("done"):
                break
            if time.time() - t0 > timeout:
                raise TimeoutError(f"AI Horde queue too slow ({timeout:.0f}s, queue position {c.get('queue_position')})")
            time.sleep(4)
        s = requests.get(f"{API}/generate/status/{job}", headers=head, timeout=30).json()
        gens = s.get("generations") or []
        if not gens or gens[0].get("censored"):
            raise RuntimeError("AI Horde returned no usable image (empty or censored)")
        img = requests.get(gens[0]["img"], timeout=60)
        img.raise_for_status()
        import io
        from PIL import Image
        out = io.BytesIO()  # Horde serves WebP; the pipeline stores PNG like the other providers
        Image.open(io.BytesIO(img.content)).convert("RGB").save(out, "PNG")
        return out.getvalue()
    except Exception:
        requests.delete(f"{API}/generate/status/{job}", headers=head, timeout=30)  # free the queue slot
        raise
