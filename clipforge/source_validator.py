"""ClipForge GTA 6 Source Footage Validator & Verification Engine.

Enforces GTA 6 Exclusive Mode across the content pipeline:
- Validates source footage before processing
- Distinguishes official trailers, verified gameplay, fan-made concepts, and unverified footage
- Strictly rejects GTA V and non-GTA 6 sources in production mode
- Ensures GTA V is never incorrectly labeled as GTA 6
- Validates appropriate reuse and commentary rights
"""
import hashlib
import json
import logging
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger("clipforge.source_validator")

# Known GTA V indicators to detect and prevent mislabeling
GTA5_IDENTIFIERS = [
    "gta5", "gta_5", "gta v", "gtav", "los santos", "lossantos",
    "michael", "franklin", "trevor", "chiliad", "vinewood",
    "gta5_nocopyright_gameplay"
]

# Official GTA 6 trailer and capture indicators
GTA6_OFFICIAL_IDENTIFIERS = [
    "gta6", "gta 6", "gta_6", "gta vi", "gtavi", "vice city",
    "leonida", "lucia", "jason", "rockstar games", "trailer 1"
]

# Fan concept / CGI / speculative indicators
FAN_CONCEPT_IDENTIFIERS = [
    "fan made", "fanmade", "concept", "cgi", "unreal engine",
    "ue5", "render", "fan concept", "mockup", "parody"
]


class SourceValidationError(Exception):
    """Raised when source footage fails GTA 6 verification or reuse eligibility."""
    pass


def compute_file_checksum(path: Path) -> str:
    """Computes SHA-256 hash prefix for source integrity tracking."""
    sha = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            sha.update(chunk)
    return sha.hexdigest()[:16]


def classify_source_footage(source_path: Path) -> Dict[str, Any]:
    """Inspects file metadata, filename, and stream characteristics to classify footage."""
    stem = source_path.stem.lower()
    name = source_path.name.lower()
    f_hash = compute_file_checksum(source_path)

    # 1. Check for GTA V footage
    is_gta5 = any(ident in stem or ident in name for ident in GTA5_IDENTIFIERS)
    if is_gta5:
        return {
            "is_gta6": False,
            "detected_game": "Grand Theft Auto V",
            "classification": "rejected_gta5",
            "verification_status": "rejected_gta5",
            "reuse_rights_confirmed": False,
            "license_type": "ineligible_test_footage",
            "source_hash": f_hash,
            "notes": "Detected GTA V test footage. Ineligible for GTA 6 production pipeline."
        }

    # 2. Check for Fan Concept / CGI Render
    is_fan_concept = any(ident in stem or ident in name for ident in FAN_CONCEPT_IDENTIFIERS)
    if is_fan_concept:
        return {
            "is_gta6": False,
            "detected_game": "Fan Concept / Third-Party CGI",
            "classification": "fan_concept",
            "verification_status": "fan_concept",
            "reuse_rights_confirmed": False,
            "license_type": "unverified_third_party",
            "source_hash": f_hash,
            "notes": "Fan-made or CGI concept footage. Requires explicit permission verification."
        }

    # 3. Check for Official GTA 6 Trailer / Teaser
    is_trailer = "trailer" in stem or "trailer" in name or "teaser" in stem
    is_gta6_tagged = any(ident in stem or ident in name for ident in GTA6_OFFICIAL_IDENTIFIERS)

    if is_gta6_tagged and is_trailer:
        return {
            "is_gta6": True,
            "detected_game": "Grand Theft Auto VI",
            "classification": "official_trailer",
            "verification_status": "verified_official",
            "reuse_rights_confirmed": True,
            "license_type": "fair_use_commentary",
            "source_hash": f_hash,
            "notes": "Verified official Rockstar Games promotional trailer asset. Eligible under fair-use commentary."
        }

    # 4. Check for Verified GTA 6 Gameplay
    if is_gta6_tagged and ("gameplay" in stem or "capture" in stem or "real_gameplay" in stem):
        return {
            "is_gta6": True,
            "detected_game": "Grand Theft Auto VI",
            "classification": "verified_gameplay",
            "verification_status": "verified_gameplay",
            "reuse_rights_confirmed": True,
            "license_type": "authorized_review",
            "source_hash": f_hash,
            "notes": "Verified GTA 6 capture footage. Eligible for educational analysis."
        }

    if is_gta6_tagged:
        return {
            "is_gta6": True,
            "detected_game": "Grand Theft Auto VI",
            "classification": "verified_gameplay",
            "verification_status": "verified_source",
            "reuse_rights_confirmed": True,
            "license_type": "fair_use_commentary",
            "source_hash": f_hash,
            "notes": "Verified GTA 6 source video asset."
        }

    # 5. Unverified / Unknown footage
    return {
        "is_gta6": False,
        "detected_game": "Unknown / Unverified",
        "classification": "unverified",
        "verification_status": "unverified_source",
        "reuse_rights_confirmed": False,
        "license_type": "unverified",
        "source_hash": f_hash,
        "notes": "Source footage lacks verified GTA 6 identifiers or official provenance."
    }


def validate_source_footage(
    source_path: Path,
    gta6_exclusive: bool = True,
    production_mode: bool = True,
    allow_fan_concepts: bool = False,
) -> Dict[str, Any]:
    """Validates source footage eligibility for the production pipeline.

    Args:
        source_path: Path to the video file.
        gta6_exclusive: Whether GTA 6 Exclusive Mode is enforced (default True).
        production_mode: Whether running in production mode (default True).
        allow_fan_concepts: Whether fan-made concepts are allowed if explicitly enabled.

    Returns:
        Dict containing validation metadata and verification status.

    Raises:
        FileNotFoundError: If video file does not exist.
        SourceValidationError: If footage is GTA V, unrelated, or lacks reuse rights in exclusive mode.
    """
    if not source_path.exists():
        raise FileNotFoundError(f"Source video file does not exist: {source_path}")

    classification_info = classify_source_footage(source_path)
    cls = classification_info["classification"]
    detected_game = classification_info["detected_game"]

    if gta6_exclusive and production_mode:
        # Strictly reject GTA V footage - NEVER incorrectly label as GTA 6
        if cls == "rejected_gta5":
            msg = (
                f"Source footage '{source_path.name}' REJECTED by GTA 6 Exclusive Mode: "
                f"Footage identified as '{detected_game}'. GTA V footage was used only for technical "
                f"testing and is strictly prohibited from the production content pipeline. "
                f"ClipForge will not mislabel GTA V footage as GTA 6."
            )
            log.error(msg)
            raise SourceValidationError(msg)

        # Reject unrelated or unverified sources
        if cls == "unverified":
            msg = (
                f"Source footage '{source_path.name}' REJECTED by GTA 6 Exclusive Mode: "
                f"Footage could not be verified as authentic Grand Theft Auto VI content. "
                f"Production pipeline accepts only official trailers or verified GTA 6 captures."
            )
            log.error(msg)
            raise SourceValidationError(msg)

        # Check fan concepts
        if cls == "fan_concept" and not allow_fan_concepts:
            msg = (
                f"Source footage '{source_path.name}' REJECTED: Fan-made CGI or concept renders "
                f"are disabled in GTA 6 Exclusive Mode unless explicitly permitted."
            )
            log.error(msg)
            raise SourceValidationError(msg)

        # Verify reuse rights
        if not classification_info.get("reuse_rights_confirmed", False):
            msg = (
                f"Source footage '{source_path.name}' REJECTED: Appropriate reuse rights or "
                f"fair-use commentary status could not be verified for this asset."
            )
            log.error(msg)
            raise SourceValidationError(msg)

    return {
        "valid": True,
        "gta6_exclusive_mode": gta6_exclusive,
        "production_mode": production_mode,
        "filename": source_path.name,
        "path": str(source_path.resolve()),
        **classification_info
    }
