"""Read-only, offline lookup of reviewed Night Files artwork."""
import argparse
import hashlib
import json
import re
from pathlib import Path

BASE = Path(__file__).resolve().parents[1] / "gpt-images"
FIELDS = ("subject", "setting", "era", "view", "mood", "style", "characters")
ID = r"[a-f0-9]{12}"


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate key: {key}")
        result[key] = value
    return result


def load_catalog(base=BASE):
    records = json.loads((base / "catalog.json").read_bytes(), object_pairs_hook=unique)
    for key, item in records.items():
        if not re.fullmatch(ID + r"/scene_[0-9]{2}[ab]\.png", key):
            raise ValueError(f"Invalid asset path: {key}")
        path = base / key
        if path.resolve() != path or hashlib.sha256(path.read_bytes()).hexdigest() != item["sha256"]:
            raise ValueError(f"Unreviewed substitution: {key}")
        tags = item["tags"]
        if not (isinstance(tags, list) and tags and item["scope"] in ("background", "story")
                and all(isinstance(s, str) and s.strip()
                        for s in [*tags, item["restriction"], *(item[f] for f in FIELDS)])
                and (item["scope"] == "story" or item["characters"] == "none")):
            raise ValueError(f"Unsafe metadata: {key}")
    return records


def words(text):
    return set(re.findall(r"\w+", text.casefold()))


def candidates(records, target, query, **filters):
    required = words(query)
    if not required or not re.fullmatch(ID, target) or not set(filters) <= set(FIELDS):
        raise ValueError("Provide a target story ID and specific search terms")
    for key, item in records.items():
        if key.split("/")[0] != target and item["scope"] != "background":
            continue
        if any(item[field].casefold() != value.casefold() for field, value in filters.items()):
            continue
        if required <= words(" ".join([*item["tags"], *(item[f] for f in FIELDS)])):
            yield key, item


def audit(base=BASE):
    records = load_catalog(base)
    paths = {p.relative_to(base).as_posix() for p in base.glob("*/*.png")}
    if not paths or paths != set(records):
        raise ValueError(f"Review missing for {sorted(paths ^ set(records))}")
    return len(records)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("audit")
    search = sub.add_parser("find")
    search.add_argument("target")
    search.add_argument("query")
    for field in FIELDS:
        search.add_argument("--" + field)
    args = parser.parse_args()
    if args.action == "audit":
        print(audit(), "indexed PNGs verified")
        return
    filters = {k: v for k, v in vars(args).items() if k in FIELDS and v}
    hits = list(candidates(load_catalog(), args.target, args.query, **filters))
    if not hits:
        raise SystemExit("No eligible candidate. Keep the shot missing.")
    for key, item in hits:
        print("REVIEW ONLY", BASE / key)
        print(" | ".join(item[f] for f in FIELDS), item["restriction"])


if __name__ == "__main__":
    main()
