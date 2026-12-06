"""Clips live on disk: clips/<id>/{clip.mp4, meta.json, title.txt, description.txt, tags.txt}."""
import json
import logging
import shutil
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional
from . import config

log = logging.getLogger("clipforge.store")
_lock = threading.RLock()


def folder(cid: str) -> Path:
    if not cid or any(sep in cid for sep in ("/", "\\", "\x00")) or cid in (".", ".."):
        raise ValueError(f"Invalid clip id: {cid!r}")
    base = config.clips_dir().resolve()
    target = (base / cid).resolve()
    if not target.is_relative_to(base) or target == base:
        raise ValueError(f"Clip id escapes clips directory: {cid!r}")
    return target


def save(cid, meta):
    with _lock:
        _save(cid, meta)


def _save(cid, meta):
    d = folder(cid)
    d.mkdir(parents=True, exist_ok=True)
    (d / "meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    (d / "title.txt").write_text(meta.get("title", ""), encoding="utf-8")
    (d / "description.txt").write_text(meta.get("description", ""), encoding="utf-8")
    (d / "tags.txt").write_text(", ".join(meta.get("tags", [])), encoding="utf-8")
    try:
        from . import database
        database.sync_from_json_store()
    except Exception as e:
        log.warning(f"Could not sync clip {cid} to sqlite: {e}")


def load(cid):
    return json.loads((folder(cid) / "meta.json").read_text(encoding="utf-8"))


def is_gta5_test_clip(meta: Dict[str, Any]) -> bool:
    """Checks whether a clip originated from GTA V test footage."""
    src = str(meta.get("source_file") or meta.get("source") or meta.get("id") or "").lower()
    return any(k in src for k in ["gta5", "gta_5", "los_santos", "bench_src"])


def archive_gta5_test_clips() -> int:
    """Archives all GTA V test clips in clips/ directory without deleting them.
    Tags them as archived and excludes them from the production publishing queue.
    """
    archived_count = 0
    clips_p = config.clips_dir()
    if not clips_p.exists():
        return 0

    with _lock:
        for d in clips_p.iterdir():
            meta_p = d / "meta.json"
            if not meta_p.exists():
                continue
            try:
                meta = json.loads(meta_p.read_text(encoding="utf-8"))
                if is_gta5_test_clip(meta):
                    changed = False
                    if not meta.get("archived"):
                        meta["archived"] = True
                        changed = True
                    if meta.get("production_queue") is not False:
                        meta["production_queue"] = False
                        changed = True
                    if meta.get("content_category") != "Archived GTA V Test Output":
                        meta["content_category"] = "Archived GTA V Test Output"
                        changed = True
                    meta["source_classification"] = "gta5_test_footage"
                    meta["verification_status"] = "archived_test_only"
                    meta["notes"] = "Archived test output from technical testing. Excluded from production publishing queue."

                    if changed:
                        _save(meta.get("id", d.name), meta)
                        archived_count += 1
                else:
                    # GTA 6 production clip
                    meta.setdefault("archived", False)
                    meta.setdefault("production_queue", True)
                    meta.setdefault("content_category", "GTA 6")
                    meta.setdefault("source_classification", meta.get("classification", "verified_gameplay"))
                    meta.setdefault("verification_status", "verified_official" if "trailer" in str(meta.get("source_file", "")).lower() else "verified_gameplay")
                    _save(meta.get("id", d.name), meta)
            except Exception as e:
                log.warning(f"Could not inspect clip {d.name} for archiving: {e}")

    log.info(f"GTA V test clips archive pass complete: {archived_count} newly archived.")
    return archived_count


def all_clips(include_archived: bool = True, production_only: bool = False) -> List[Dict[str, Any]]:
    out = []
    clips_p = config.clips_dir()
    if not clips_p.exists():
        return out

    for d in sorted(clips_p.iterdir(), reverse=True):
        meta_p = d / "meta.json"
        if meta_p.exists():
            try:
                m = json.loads(meta_p.read_text(encoding="utf-8"))
                # Attach GTA 6 / archived metadata if not present
                if is_gta5_test_clip(m):
                    m["archived"] = True
                    m["production_queue"] = False
                    m["content_category"] = "Archived GTA V Test Output"
                    m["source_classification"] = "gta5_test_footage"
                    m["verification_status"] = "archived_test_only"
                else:
                    m.setdefault("archived", False)
                    m.setdefault("production_queue", True)
                    m.setdefault("content_category", "GTA 6")
                    m.setdefault("source_classification", m.get("classification", "verified_gameplay"))
                    m.setdefault("verification_status", "verified_official" if "trailer" in str(m.get("source_file", "")).lower() else "verified_gameplay")

                if production_only and m.get("archived", False):
                    continue
                if not include_archived and m.get("archived", False):
                    continue
                m["cover_9_16_exists"] = (d / "cover_9_16.jpg").exists()
                m["thumbnail_16_9_exists"] = (d / "thumbnail_16_9.jpg").exists()
                out.append(m)
            except Exception:
                pass
    return out


def delete(cid):
    shutil.rmtree(folder(cid), ignore_errors=True)


def update(cid, **kw):
    """Atomic read-modify-write (several threads touch a clip: poster, thumbnailer, UI)."""
    with _lock:
        m = load(cid)
        m.update(kw)
        _save(cid, m)
        return m


# ---- which source files (live chunks / downloads) were already analysed - survives restarts
_PF = config.DATA / "processed.json"


def _processed():
    try:
        return set(json.loads(_PF.read_text()))
    except Exception:
        return set()


def is_processed(path):
    return str(path) in _processed()


def mark_processed(path):
    with _lock:
        p = _processed()
        p.add(str(path))
        _PF.write_text(json.dumps(sorted(p)))
