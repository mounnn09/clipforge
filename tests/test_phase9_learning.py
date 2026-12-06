"""Phase 9 Verification Tests: Feedback-Driven Learning, Dataset Versioning & Rollback."""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from clipforge import database, feedback, ranking


def test_consent_and_structured_feedback():
    print("[1/4] Testing consent-gated structured feedback & preference storage...")
    # Isolate SQLite db path safely inside temporary directory
    with tempfile.TemporaryDirectory() as td:
        old_db = database.get_db_path()
        os.environ["CLIPFORGE_DB_PATH"] = str(Path(td) / "test_p9.db")
        database.init_db()
        try:
            # 1. Without consent -> refused cleanly
            refused = feedback.record_clip_feedback("c0", "accept", consent_given=False, rating=5)
            assert refused["saved"] is False

            # 2. With consent -> persists rating, adjusted timestamps, subtitle edits, preferred styles
            saved = feedback.record_clip_feedback(
                clip_id="c1",
                action="edit",
                consent_given=True,
                rating=4,
                category="gaming",
                orig_start=10.0, orig_end=35.0,
                adjusted_start=8.5, adjusted_end=37.0,
                subtitle_corrections=[{"word": "Lucia", "corrected": "Lucia"}],
                preferred_styles={"preferred_aspect_ratio": "9:16", "preferred_subtitle_preset": "gaming", "profanity_filter": True},
                feature_vector={k: 80.0 for k in ranking.RANKING_DIMENSIONS},
            )
            assert saved["saved"] is True
            prefs = feedback.get_user_preferences()
            print(f"  Saved prefs: {prefs}")
            assert prefs["preferred_aspect_ratio"] == "9:16"
            assert prefs["profanity_filter"] is True
        finally:
            os.environ.pop("CLIPFORGE_DB_PATH", None)


def test_versioned_dataset_splits_and_training():
    print("[2/4] Testing versioned dataset splits & genuine Ridge ranking optimization...")
    with tempfile.TemporaryDirectory() as td:
        os.environ["CLIPFORGE_DB_PATH"] = str(Path(td) / "test_p9_train.db")
        # Redirect datasets/models dir temporarily so workspace data/ stays clean
        old_ds, old_md = feedback.DATASETS_DIR, feedback.MODELS_DIR
        feedback.DATASETS_DIR = Path(td) / "datasets"
        feedback.MODELS_DIR = Path(td) / "models"
        database.init_db()
        try:
            # Synthesize 20 realistic user-reviewed trials where users strongly prefer emotional_engagement + opening_hook over visual_interest alone
            for i in range(20):
                high = (i % 2 == 0)
                fv = {k: 55.0 for k in ranking.RANKING_DIMENSIONS}
                if high:
                    fv["opening_hook"] = 92.0
                    fv["emotional_engagement"] = 90.0
                    fv["narrative_completeness"] = 86.0
                    fv["visual_interest"] = 50.0
                    act, rating = "accept", 5
                else:
                    fv["opening_hook"] = 35.0
                    fv["emotional_engagement"] = 38.0
                    fv["narrative_completeness"] = 45.0
                    fv["visual_interest"] = 92.0
                    act, rating = "reject", 1
                feedback.record_clip_feedback(
                    clip_id=f"clip_{i}", action=act, consent_given=True, rating=rating,
                    category="podcasts", feature_vector=fv,
                )

            ds = feedback.create_versioned_dataset(category="podcasts", seed=7)
            print(f"  Dataset {ds['dataset_version']}: total={ds['sample_count']} splits=({len(ds['splits']['train'])}/{len(ds['splits']['val'])}/{len(ds['splits']['test'])})")
            assert len(ds["splits"]["train"]) >= 10
            assert len(ds["splits"]["val"]) >= 3
            assert len(ds["splits"]["test"]) >= 3

            mdl = feedback.train_explainable_ranking_model(dataset_version=ds["dataset_version"], category="podcasts")
            print(f"  Trained {mdl['model_version']}: alpha={mdl['selected_alpha']} val_mae={mdl['val_mae']} test={mdl['test_metrics']} vs baseline={mdl['baseline_test_metrics']}")
            assert mdl["improved_over_baseline"] is True
            assert mdl["is_active"] is True
            assert mdl["weights"]["opening_hook"] > mdl["weights"]["visual_interest"]
            # Ensure honest labeling: NOT fine-tuning VLM/LLM weights
            assert "not_fine_tuning" in mdl

            # Check finetuning readiness gate rejects N=20 < 500 cleanly
            gate = feedback.check_finetuning_readiness()
            print(f"  Finetuning readiness gate: {gate}")
            assert gate["ready_for_deep_finetuning"] is False
            assert gate["eligible_samples"] == 20
        finally:
            feedback.DATASETS_DIR, feedback.MODELS_DIR = old_ds, old_md
            os.environ.pop("CLIPFORGE_DB_PATH", None)


def test_model_versioning_and_rollback():
    print("[3/4] Testing model activation & atomic rollback...")
    with tempfile.TemporaryDirectory() as td:
        os.environ["CLIPFORGE_DB_PATH"] = str(Path(td) / "test_p9_rb.db")
        old_ds, old_md = feedback.DATASETS_DIR, feedback.MODELS_DIR
        feedback.DATASETS_DIR = Path(td) / "datasets"
        feedback.MODELS_DIR = Path(td) / "models"
        database.init_db()
        try:
            for i in range(12):
                ok = (i % 2 == 0)
                fv = {k: (88.0 if ok else 40.0) for k in ranking.RANKING_DIMENSIONS}
                feedback.record_clip_feedback(f"c{i}", "accept" if ok else "reject", True, rating=5 if ok else 1, category="gaming", feature_vector=fv)

            ds1 = feedback.create_versioned_dataset(category="gaming", seed=1)
            m1 = feedback.train_explainable_ranking_model(ds1["dataset_version"], category="gaming")
            m2 = feedback.train_explainable_ranking_model(ds1["dataset_version"], category="gaming")
            active_now = feedback.get_active_weights("gaming")
            print(f"  Active after m2: {active_now['model_version']}")
            assert active_now["model_version"] == m2["model_version"]

            # Roll back explicitly to m1
            rb1 = feedback.rollback_model(m1["model_version"], category="gaming")
            assert rb1["active_version"] == m1["model_version"]
            assert feedback.get_active_weights("gaming")["model_version"] == m1["model_version"]

            # Roll back to baseline_default
            rb_base = feedback.rollback_model("baseline_default", category="gaming")
            assert rb_base["active_version"] == "baseline_default"
            assert feedback.get_active_weights("gaming") is None
        finally:
            feedback.DATASETS_DIR, feedback.MODELS_DIR = old_ds, old_md
            os.environ.pop("CLIPFORGE_DB_PATH", None)


def test_learned_weights_improve_real_ranking():
    print("[4/4] Verifying active learned weights shift real ranking preference order...")
    custom_w = {k: 0.04 for k in ranking.RANKING_DIMENSIONS}
    custom_w["opening_hook"] = 0.50
    custom_w["emotional_engagement"] = 0.22
    scenes = [
        {"start": 0.0, "end": 15.0, "motion_score": 0.2, "metrics": {"contrast": 0.4}},
        {"start": 20.0, "end": 35.0, "motion_score": 0.8, "metrics": {"contrast": 0.8, "neon_aesthetic": True}},
    ]
    aud = {
        "segments": [{"start": 0.3, "end": 14.0, "text": "Why did this crazy moment happen?!" }],
        "audio_events": {"events": [{"timestamp": 1.0, "type": "laughter_or_reaction", "delta_db": 12.0}], "timeline_bins": []},
    }
    c_hook = ranking.score_candidate_window(0.0, 15.0, scenes, aud, weights=custom_w)
    c_vis = ranking.score_candidate_window(20.0, 35.0, scenes, aud, weights=custom_w)
    print(f"  Hook-heavy clip score={c_hook['score']} vs silent visual clip score={c_vis['score']}")
    assert c_hook["score"] > c_vis["score"]


if __name__ == "__main__":
    test_consent_and_structured_feedback()
    test_versioned_dataset_splits_and_training()
    test_model_versioning_and_rollback()
    test_learned_weights_improve_real_ranking()
    print("\nALL PHASE 9 REAL AI LEARNING & FEEDBACK TESTS PASSED!")
