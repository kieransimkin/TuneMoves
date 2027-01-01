"""Deterministic, leakage-aware planning of a single private research export."""
from collections import defaultdict
import re

from .gobshite_annotations import digest, integer, pin
from .gobshite_corpus import MAX_MANIFEST, _entry, _live_check, _manifest, _read, _require, _root

SCHEMA = "tunemoves.research-dataset-plan.v1"
SPLITS = ("train", "validation", "test")


def _ident(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", value)


def _links(entry):
    """Use only source and speaker identities bound to the live reviewed record."""
    record, review, grant = entry["record"], entry["review"], entry["grant"]
    source = record["source"]
    origin = record["context"]["origin"]
    speaker, session = review["speaker"], source["session"]
    capture, group, pcm = origin["capture_receipt_sha256"], record["group_sha256"], source["pcm_sha256"]
    _require(_ident(speaker) and isinstance(session, str) and 0 < len(session) <= 2000
             and all(pin(v) for v in (capture, group, pcm, record["grant_id"]))
             and digest(grant) == record["grant_id"]
             and grant["speaker"] == speaker and grant["source_pcm_sha256"] == pcm
             and grant["group_sha256"] == group and grant["capture_receipt_sha256"] == capture
             and isinstance(grant.get("research_basis"), dict))
    keys = {("speaker", speaker), ("session", session), ("capture", capture),
            ("group", group), ("source-pcm", pcm)}
    if "discovery" in record:
        parent = record["discovery"]["parent_source"]
        _require(pin(parent["pcm_sha256"]) and isinstance(parent["session"], str)
                 and 0 < len(parent["session"]) <= 2000)
        keys.update({("source-pcm", parent["pcm_sha256"]), ("session", parent["session"])})
    return keys


def _components(links):
    """Connected components, including transitive links across identity types."""
    parents = {key: key for key in links}

    def root(key):
        while parents[key] != key:
            parents[key] = parents[parents[key]]
            key = parents[key]
        return key

    owners = {}
    for key in sorted(links):
        for link in sorted(links[key]):
            other = owners.setdefault(link, key)
            a, b = sorted((root(key), root(other)))
            parents[b] = a
    groups = defaultdict(list)
    for key in sorted(links):
        groups[root(key)].append(key)
    return list(groups.values())


def plan_research_dataset(directory, *, manifest_sha256, revalidate, seed=42, progress=None):
    """Plan splits by connected component, not by clip; no training authority.

    Scope is one export only. A trusted current full-manifest revalidation is
    mandatory. The plan contains references, not new WAVs or transcript text.
    """
    _require(integer(seed, 0, 2**32-1) and callable(revalidate))
    report = progress if progress is not None else lambda _: None
    root = _root(directory)
    report("Reading pinned research dataset manifest")
    raw, doc, entries = _manifest(root, manifest_sha256)
    links, rows, seen_pcm = {}, {}, set()
    for number, entry in enumerate(entries, 1):
        rate, channels, frames, view = _entry(entry, doc)
        key, pcm = entry["id"], entry["audio"]["pcm_sha256"]
        _require(pcm not in seen_pcm)
        seen_pcm.add(pcm)
        links[key] = _links(entry)
        _require(bool(entry["review"]["transcript"].strip()))
        rows[key] = dict(clip_id=key, review_sha256=entry["review_sha256"],
                         pcm_sha256=pcm, wav_sha256=entry["audio"]["wav_sha256"],
                         sample_rate=rate, channels=channels, frames=frames,
                         annotation_state=("legacy" if view is None else
                            "staged-text-matches" if view["final_transcript_matches"]
                            else "staged-text-differs"))
        if number % 25 == 0 or number == len(entries):
            report(f"Checked {number}/{len(entries)} dataset entries")
    report("Revalidating complete corpus rights, qualification and audio")
    _live_check(root, manifest_sha256, len(entries), revalidate)
    report("Planning connected source and speaker components")
    groups = _components(links)
    ranked = sorted((digest(members), members) for members in groups)
    ranked.sort(key=lambda pair: (digest({"seed": seed, "component": pair[0]}), pair[0]))
    n = len(ranked)
    # Allocate by component count, not duration. Never split a component
    # merely to force an exact ratio; fewer than three cannot make 3 splits.
    holdout = max(1, n // 10)
    summary = {k: dict(components=0, clips=0, frames_by_rate={}) for k in (*SPLITS, "unassigned")}
    for i, (component, members) in enumerate(ranked):
        split = ("unassigned" if n < 3 else "validation" if i < holdout
                 else "test" if i < 2 * holdout else "train")
        bucket = summary[split]
        bucket["components"] += 1
        for key in members:
            row = rows[key]
            row.update(component_sha256=component, split=split)
            bucket["clips"] += 1
            rate = str(row["sample_rate"])
            bucket["frames_by_rate"][rate] = bucket["frames_by_rate"].get(rate, 0) + row["frames"]
    _require(_read(root / "manifest.json", MAX_MANIFEST) == raw)
    result = dict(schema=SCHEMA, manifest_sha256=manifest_sha256,
                  qualification_sha256=doc["qualification_sha256"], seed=seed,
                  allocation="seeded-connected-component-count-80-10-10-v1",
                  split_state="planned" if n >= 3 else "insufficient-independent-components",
                  component_count=n, splits=summary, entries=[rows[k] for k in sorted(rows)],
                  scope="single-export", live_revalidation_required=True,
                  training_authorized=False, commercial_use=False, public_redistribution=False)
    report("Dataset plan prepared; training not authorized")
    return result
