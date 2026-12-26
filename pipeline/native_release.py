"""Native-only reservations are independent of retries, bank age, cache and delivery history."""
import re

# The video goes directly to Night Files Studio after internal QC. Never enqueue either platform.
RESERVED = {
    "be20eaefa8f1": re.compile(r"\b(?:wendigo|windigo|wiindigoo)\b", re.I),
    "d711cac708cb": re.compile(r"\bbell[\s-]+witch\b", re.I),
}


def reserved(record):
    text = " ".join(str(record.get(field) or "") for field in
                    ("title", "yt_title", "case", "source", "caption_text", "premise", "hook_line"))
    return record.get("story_id") in RESERVED or any(rule.search(text) for rule in RESERVED.values())


def require_automatic(record):
    if reserved(record):
        raise RuntimeError("Native-only release reserved. Automatic generation and delivery blocked.")
