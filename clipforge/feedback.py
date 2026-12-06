"""Feedback-Driven Supervised Learning, Dataset Versioning & Model Registry (Phase 9).

Strictly distinguishes:
1. User preference storage (aspect ratio, subtitle preset, editing style).
2. Explicit consent-gated structured feedback logging (accept/reject, 1-5 rating,
   timestamp corrections, subtitle edits).
3. Dataset versioning with reproducible Train / Validation / Test splits.
4. Genuine supervised linear ridge weight calibration & regularization selection
   using NumPy on actual tabular ranking feature vectors (NEVER confused with VLM fine-tuning).
5. Formal readiness gate requiring >= 500 consent-verified reviewed samples before any deep fine-tuning.
6. Model registry with version promotion and instant rollback.
"""
import datetime
import hashlib
import json
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from . import config, database, ranking

LEARNING_DIR = config.DATA / "learning"
DATASETS_DIR = LEARNING_DIR / "datasets"
MODELS_DIR = LEARNING_DIR / "models"

MIN_FINETUNING_SAMPLES = 500


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def record_clip_feedback(
    clip_id: str,
    action: str,
    consent_given: bool,
    rating: Optional[int] = None,
    category: str = "general",
    orig_start: Optional[float] = None,
    orig_end: Optional[float] = None,
    adjusted_start: Optional[float] = None,
    adjusted_end: Optional[float] = None,
    subtitle_corrections: Optional[List[Dict[str, Any]]] = None,
    preferred_styles: Optional[Dict[str, Any]] = None,
    feature_vector: Optional[Dict[str, float]] = None,
    human_reviewed: bool = True,
    license_verified: bool = True,
) -> Dict[str, Any]:
    """Persist structured feedback ONLY when explicit user consent is granted."""
    if not consent_given:
        return {
            "saved": False,
            "consent_given": False,
            "reason": "Feedback not persisted because explicit user consent was not granted.",
        }

    act = (action or "").strip().lower()
    if act not in ("accept", "reject", "edit", "rate"):
        raise ValueError(f"Unsupported feedback action '{action}'. Must be accept, reject, edit, or rate.")

    if rating is not None:
        rating = max(1, min(5, int(rating)))

    database.init_db()
    fid = f"fb_{uuid.uuid4().hex[:12]}"
    ts = _now_iso()

    with database.get_db() as conn:
        conn.execute(
            """INSERT INTO user_feedback (
                feedback_id, clip_id, category, action, rating,
                orig_start, orig_end, adjusted_start, adjusted_end,
                subtitle_corrections_json, preferred_styles_json, feature_vector_json,
                consent_given, human_reviewed, license_verified, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                fid, str(clip_id), category or "general", act, rating,
                orig_start, orig_end, adjusted_start, adjusted_end,
                json.dumps(subtitle_corrections or []),
                json.dumps(preferred_styles or {}),
                json.dumps(feature_vector or {}),
                1, 1 if human_reviewed else 0, 1 if license_verified else 0, ts,
            ),
        )
        if preferred_styles:
            save_user_preferences(preferred_styles, consent_given=True, _conn=conn)

    return {
        "saved": True,
        "feedback_id": fid,
        "consent_given": True,
        "clip_id": clip_id,
        "action": act,
        "rating": rating,
        "created_at": ts,
    }


def save_user_preferences(
    prefs: Dict[str, Any],
    consent_given: bool = True,
    _conn=None,
) -> Dict[str, Any]:
    """Store explicit editing/subtitle/aspect preferences cleanly (separate from ML training)."""
    if not consent_given:
        return {"saved": False, "consent_given": False}
    database.init_db()
    ts = _now_iso()

    def _write(conn):
        for k, v in (prefs or {}).items():
            conn.execute(
                """INSERT INTO user_preferences (pref_key, value_json, consent_given, updated_at)
                VALUES (?, ?, 1, ?)
                ON CONFLICT(pref_key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at""",
                (str(k), json.dumps(v), ts),
            )

    if _conn is not None:
        _write(_conn)
    else:
        with database.get_db() as conn:
            _write(conn)
    return {"saved": True, "preferences": prefs, "updated_at": ts}


def get_user_preferences() -> Dict[str, Any]:
    database.init_db()
    with database.get_db() as conn:
        rows = conn.execute("SELECT pref_key, value_json FROM user_preferences WHERE consent_given=1").fetchall()
    out = {}
    for r in rows:
        try:
            out[r["pref_key"]] = json.loads(r["value_json"])
        except Exception:
            out[r["pref_key"]] = r["value_json"]
    return out


def list_feedback(category: Optional[str] = None, consent_only: bool = True) -> List[Dict[str, Any]]:
    database.init_db()
    query = "SELECT * FROM user_feedback WHERE 1=1"
    params: list = []
    if consent_only:
        query += " AND consent_given=1"
    if category and category != "global":
        query += " AND category=?"
        params.append(category)
    query += " ORDER BY created_at ASC"

    with database.get_db() as conn:
        rows = conn.execute(query, params).fetchall()

    items: List[Dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        for jf, key in (("feature_vector_json", "feature_vector"), ("preferred_styles_json", "preferred_styles"), ("subtitle_corrections_json", "subtitle_corrections")):
            try:
                d[key] = json.loads(d.get(jf) or ("{}" if jf != "subtitle_corrections_json" else "[]"))
            except Exception:
                d[key] = {} if jf != "subtitle_corrections_json" else []
        items.append(d)
    return items


def _compute_supervision_target(row: Dict[str, Any]) -> float:
    """Convert real user feedback row into continuous quality target in [0.0, 1.0]."""
    act = row.get("action", "")
    rating = row.get("rating")
    if rating is not None:
        base = (float(rating) - 1.0) / 4.0
        if act == "reject":
            base = min(base, 0.20)
        elif act == "accept":
            base = max(base, 0.65)
    else:
        base = 0.85 if act == "accept" else (0.10 if act == "reject" else 0.55)

    # Penalize boundary error when user had to adjust start/end timestamps
    if row.get("orig_start") is not None and row.get("adjusted_start") is not None:
        shift = abs(float(row["adjusted_start"]) - float(row["orig_start"])) + abs(float(row.get("adjusted_end") or 0) - float(row.get("orig_end") or 0))
        base -= min(0.25, shift * 0.025)
    return float(max(0.0, min(1.0, base)))


def create_versioned_dataset(
    category: Optional[str] = None,
    seed: int = 42,
    train_frac: float = 0.60,
    val_frac: float = 0.20,
) -> Dict[str, Any]:
    """Create an immutable versioned dataset with reproducible train/val/test splits."""
    rows = list_feedback(category=category, consent_only=True)
    # Keep only rows that include genuine feature vectors for supervised training
    usable = []
    for r in rows:
        fv = r.get("feature_vector") or {}
        if all(k in fv for k in ranking.RANKING_DIMENSIONS):
            usable.append({
                "feedback_id": r["feedback_id"],
                "clip_id": r["clip_id"],
                "category": r["category"],
                "features": [float(fv[k]) / 100.0 for k in ranking.RANKING_DIMENSIONS],
                "target": _compute_supervision_target(r),
                "human_reviewed": bool(r.get("human_reviewed")),
                "license_verified": bool(r.get("license_verified")),
            })

    if len(usable) < 5:
        raise ValueError(f"Need at least 5 consent-verified feedback samples with feature vectors (found {len(usable)}).")

    rng = np.random.default_rng(seed)
    idx = np.arange(len(usable))
    rng.shuffle(idx)
    shuffled = [usable[i] for i in idx]

    n = len(shuffled)
    n_train = max(2, int(round(n * train_frac)))
    n_val = max(1, int(round(n * val_frac)))
    if n_train + n_val >= n:
        n_train = max(2, n - 2)
        n_val = 1

    splits = {
        "train": shuffled[:n_train],
        "val": shuffled[n_train:n_train + n_val],
        "test": shuffled[n_train + n_val:],
    }
    payload_bytes = json.dumps(splits, sort_keys=True).encode("utf-8")
    ds_hash = hashlib.sha256(payload_bytes).hexdigest()[:12]
    ds_ver = f"ds_v_{ds_hash}"

    DATASETS_DIR.mkdir(parents=True, exist_ok=True)
    manifest_path = DATASETS_DIR / f"{ds_ver}.json"
    manifest = {
        "dataset_version": ds_ver,
        "dataset_hash": ds_hash,
        "category": category or "global",
        "seed": seed,
        "feature_names": list(ranking.RANKING_DIMENSIONS),
        "sample_count": n,
        "splits": splits,
        "created_at": _now_iso(),
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    database.init_db()
    with database.get_db() as conn:
        conn.execute(
            """INSERT OR REPLACE INTO training_datasets
            (dataset_version, sample_count, train_count, val_count, test_count, dataset_hash, manifest_path, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (ds_ver, n, len(splits["train"]), len(splits["val"]), len(splits["test"]), ds_hash, str(manifest_path), manifest["created_at"]),
        )
    return manifest


def _eval_ranking_predictions(y_true: np.ndarray, y_pred: np.ndarray) -> Dict[str, float]:
    """Compute held-out test metrics: MAE, Pairwise Concordance, Precision@top, NDCG."""
    mae = float(np.mean(np.abs(y_true - y_pred)))
    n = len(y_true)
    if n < 2:
        return {"mae": round(mae, 4), "pairwise_accuracy": 1.0, "ndcg": 1.0}

    concordant = 0
    pairs = 0
    for i in range(n):
        for j in range(i + 1, n):
            if abs(y_true[i] - y_true[j]) < 0.05:
                continue
            pairs += 1
            if (y_true[i] - y_true[j]) * (y_pred[i] - y_pred[j]) > 0:
                concordant += 1
    pairwise_acc = float(concordant / pairs) if pairs > 0 else 1.0

    # Compute full-list NDCG
    order_pred = np.argsort(-y_pred)
    order_ideal = np.argsort(-y_true)
    discounts = 1.0 / np.log2(np.arange(2, n + 2))
    dcg = float(np.sum((2.0 ** y_true[order_pred] - 1.0) * discounts))
    idcg = float(np.sum((2.0 ** y_true[order_ideal] - 1.0) * discounts))
    ndcg = float(dcg / idcg) if idcg > 1e-9 else 1.0

    return {
        "mae": round(mae, 4),
        "pairwise_accuracy": round(pairwise_acc, 4),
        "ndcg": round(ndcg, 4),
    }


def train_explainable_ranking_model(
    dataset_version: Optional[str] = None,
    category: Optional[str] = None,
    activate_if_improved: bool = True,
) -> Dict[str, Any]:
    """Fit an explainable L2-regularized Ridge regression over the 10 clip dimensions
    using explicit train/val/test splits and compare test NDCG & pairwise accuracy vs baseline.
    """
    if dataset_version:
        manifest_path = DATASETS_DIR / f"{dataset_version}.json"
        if not manifest_path.exists():
            raise FileNotFoundError(f"Dataset version not found: {dataset_version}")
        ds = json.loads(manifest_path.read_text(encoding="utf-8"))
    else:
        ds = create_versioned_dataset(category=category)
        dataset_version = ds["dataset_version"]

    tr = ds["splits"]["train"]
    va = ds["splits"]["val"]
    te = ds["splits"]["test"]

    X_tr = np.array([s["features"] for s in tr], dtype=np.float64)
    y_tr = np.array([s["target"] for s in tr], dtype=np.float64)
    X_va = np.array([s["features"] for s in va], dtype=np.float64)
    y_va = np.array([s["target"] for s in va], dtype=np.float64)
    X_te = np.array([s["features"] for s in te], dtype=np.float64)
    y_te = np.array([s["target"] for s in te], dtype=np.float64)

    base_w_dict = ranking.get_adaptive_weights(category=None if category == "global" else category)
    w_prior = np.array([base_w_dict[k] for k in ranking.RANKING_DIMENSIONS], dtype=np.float64)

    # Regularized Ridge centering around adaptive prior: min ||X w - y||^2 + alpha ||w - w_prior||^2
    # Closed-form solution: w = (X^T X + alpha I)^-1 (X^T y + alpha w_prior)
    best_alpha = 1.0
    best_val_mae = 1e9
    best_w = w_prior
    dim = X_tr.shape[1]
    eye = np.eye(dim, dtype=np.float64)

    for alpha in (0.05, 0.25, 1.0, 3.0, 8.0):
        A = X_tr.T @ X_tr + alpha * eye
        b = X_tr.T @ y_tr + alpha * w_prior
        w_cand = np.linalg.solve(A, b)
        # Enforce non-negative explainable feature weights & simplex normalization
        w_cand = np.clip(w_cand, 0.01, None)
        w_cand = w_cand / float(np.sum(w_cand))
        val_pred = X_va @ w_cand
        val_mae = float(np.mean(np.abs(y_va - val_pred)))
        if val_mae < best_val_mae:
            best_val_mae = val_mae
            best_alpha = alpha
            best_w = w_cand

    baseline_test_metrics = _eval_ranking_predictions(y_te, X_te @ w_prior)
    trained_test_metrics = _eval_ranking_predictions(y_te, X_te @ best_w)

    learned_weights = {
        dim_name: round(float(best_w[i]), 4)
        for i, dim_name in enumerate(ranking.RANKING_DIMENSIONS)
    }

    mdl_ver = f"mdl_{datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:6]}"
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    model_artifact = {
        "model_version": mdl_ver,
        "model_type": "explainable_ridge_prior_calibrated",
        "not_fine_tuning": "Trained via supervised ridge optimization over 10 ranking criteria; VLM/LLM weights unmodified.",
        "category": category or "global",
        "dataset_version": dataset_version,
        "selected_alpha": best_alpha,
        "val_mae": round(best_val_mae, 4),
        "weights": learned_weights,
        "baseline_test_metrics": baseline_test_metrics,
        "test_metrics": trained_test_metrics,
        "improved_over_baseline": (
            trained_test_metrics["ndcg"] >= baseline_test_metrics["ndcg"]
            and trained_test_metrics["mae"] <= baseline_test_metrics["mae"] + 0.02
        ),
        "created_at": _now_iso(),
    }
    (MODELS_DIR / f"{mdl_ver}.json").write_text(json.dumps(model_artifact, indent=2), encoding="utf-8")

    activate = bool(activate_if_improved and model_artifact["improved_over_baseline"])
    database.init_db()
    with database.get_db() as conn:
        if activate:
            conn.execute("UPDATE model_registry SET is_active=0 WHERE category=?", (model_artifact["category"],))
        conn.execute(
            """INSERT INTO model_registry
            (model_version, model_type, category, dataset_version, weights_json, metrics_json, is_active, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                mdl_ver, model_artifact["model_type"], model_artifact["category"],
                dataset_version, json.dumps(learned_weights),
                json.dumps({"baseline_test": baseline_test_metrics, "test": trained_test_metrics}),
                1 if activate else 0, model_artifact["created_at"],
            ),
        )

    model_artifact["is_active"] = activate
    return model_artifact


def get_active_weights(category: str = "global") -> Optional[Dict[str, Any]]:
    """Fetch currently promoted learned weights for a category or global scope."""
    database.init_db()
    with database.get_db() as conn:
        row = conn.execute(
            "SELECT * FROM model_registry WHERE category=? AND is_active=1 ORDER BY created_at DESC LIMIT 1",
            (category,),
        ).fetchone()
        if not row and category != "global":
            row = conn.execute(
                "SELECT * FROM model_registry WHERE category='global' AND is_active=1 ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
    if not row:
        return None
    d = dict(row)
    d["weights"] = json.loads(d["weights_json"])
    d["metrics"] = json.loads(d["metrics_json"])
    return d


def rollback_model(target_version: Optional[str] = None, category: str = "global") -> Dict[str, Any]:
    """Atomically roll back active ranking model to an earlier version or revert to clean heuristic baseline."""
    database.init_db()
    with database.get_db() as conn:
        if target_version in (None, "", "baseline_default"):
            conn.execute("UPDATE model_registry SET is_active=0 WHERE category=?", (category,))
            return {"rolled_back": True, "active_version": "baseline_default", "category": category}

        row = conn.execute("SELECT * FROM model_registry WHERE model_version=?", (target_version,)).fetchone()
        if not row:
            raise ValueError(f"Model version '{target_version}' not found in registry.")
        cat = row["category"]
        conn.execute("UPDATE model_registry SET is_active=0 WHERE category=?", (cat,))
        conn.execute("UPDATE model_registry SET is_active=1 WHERE model_version=?", (target_version,))
        return {"rolled_back": True, "active_version": target_version, "category": cat}


def check_finetuning_readiness() -> Dict[str, Any]:
    """Gate heavy model fine-tuning behind sufficient reviewed, licensed, consented samples."""
    rows = list_feedback(consent_only=True)
    qualified = [r for r in rows if r.get("human_reviewed") and r.get("license_verified")]
    count = len(qualified)
    return {
        "eligible_samples": count,
        "required_minimum": MIN_FINETUNING_SAMPLES,
        "ready_for_deep_finetuning": count >= MIN_FINETUNING_SAMPLES,
        "recommended_training_tier": (
            "supervised_finetuning_eligible" if count >= MIN_FINETUNING_SAMPLES
            else "explainable_supervised_ridge_ranking_only"
        ),
        "note": (
            f"Only {count}/{MIN_FINETUNING_SAMPLES} human-reviewed consented samples exist; "
            "using lightweight explainable Ridge ranking calibration without fabricating fine-tuning."
            if count < MIN_FINETUNING_SAMPLES
            else "Minimum reviewed & licensed dataset threshold met for fine-tuning."
        ),
    }
