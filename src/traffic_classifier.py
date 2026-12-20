"""LightGBM session-level traffic classifier and confidence-aware edge policy layer.

Extracts behavioral and signature features directly inside DuckDB (including exact
Shannon endpoint entropy and timestamp-derived inter-request gaps), trains a
lightweight multi-class LightGBM classifier in under 2 seconds, persists the bundle
to ``data/traffic_model.joblib``, and recommends edge routing actions.
"""

from __future__ import annotations

import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

import duckdb
import joblib
import numpy as np
import pandas as pd
from lightgbm import LGBMClassifier
from sklearn.metrics import (
    accuracy_score,
    confusion_matrix,
    precision_recall_fscore_support,
)
from sklearn.model_selection import train_test_split

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import Settings, get_settings

LABEL_CLASSES: Tuple[str, ...] = (
    "Friendly_AI_Agent",
    "Hostile_Scraper",
    "Human_Shopper",
)
LABEL_TO_IDX: Dict[str, int] = {lbl: idx for idx, lbl in enumerate(LABEL_CLASSES)}
IDX_TO_LABEL: Dict[int, str] = {idx: lbl for idx, lbl in enumerate(LABEL_CLASSES)}

FEATURE_COLUMNS: Tuple[str, ...] = (
    "requests_per_minute",
    "endpoint_entropy",
    "avg_request_interval_ms",
    "p95_request_interval_ms",
    "cart_progression_ratio",
    "ua_signature_score",
    "event_count",
    "avg_payload_bytes",
    "product_endpoint_ratio",
    "structured_endpoint_ratio",
)

EDGE_POLICY_MAP: Dict[str, str] = {
    "Human_Shopper": "ALLOW_HUMAN",
    "Hostile_Scraper": "TARPIT_OR_BLOCK_SCRAPER",
    "Friendly_AI_Agent": "SERVE_FAST_LLM_JSON_FEED",
}

RISK_TIER_MAP: Dict[str, str] = {
    "ALLOW_HUMAN": "LOW",
    "SERVE_FAST_LLM_JSON_FEED": "TRUSTED_AGENT",
    "TARPIT_OR_BLOCK_SCRAPER": "HIGH",
}

SESSION_FEATURES_SQL = """
WITH ordered AS (
    SELECT
        session_id,
        traffic_type,
        timestamp,
        event_id,
        endpoint,
        user_agent,
        payload_bytes,
        cart_added,
        purchased,
        ROW_NUMBER() OVER (PARTITION BY session_id ORDER BY timestamp, event_id) AS seq_num,
        LAG(timestamp) OVER (PARTITION BY session_id ORDER BY timestamp, event_id) AS prev_ts
    FROM web_traffic_logs
),
gaps AS (
    SELECT
        session_id,
        traffic_type,
        timestamp,
        endpoint,
        user_agent,
        payload_bytes,
        cart_added,
        purchased,
        seq_num,
        CASE
            WHEN prev_ts IS NULL THEN NULL
            ELSE DATE_DIFF('millisecond', prev_ts, timestamp)
        END AS gap_ms
    FROM ordered
),
endpoint_counts AS (
    SELECT
        session_id,
        endpoint,
        COUNT(*) AS ep_cnt
    FROM web_traffic_logs
    GROUP BY session_id, endpoint
),
session_totals AS (
    SELECT session_id, SUM(ep_cnt) AS tot_cnt
    FROM endpoint_counts
    GROUP BY session_id
),
entropy_cte AS (
    SELECT
        ec.session_id,
        ROUND(
            -SUM(
                (ec.ep_cnt * 1.0 / st.tot_cnt)
                * LOG2(ec.ep_cnt * 1.0 / st.tot_cnt)
            ),
            4
        ) AS endpoint_entropy
    FROM endpoint_counts ec
    INNER JOIN session_totals st ON ec.session_id = st.session_id
    GROUP BY ec.session_id
),
session_agg AS (
    SELECT
        g.session_id,
        ANY_VALUE(g.traffic_type) AS traffic_type,
        COUNT(*) AS event_count,
        DATE_DIFF('millisecond', MIN(g.timestamp), MAX(g.timestamp)) AS duration_ms,
        ROUND(
            COUNT(*) * 60000.0 / GREATEST(DATE_DIFF('millisecond', MIN(g.timestamp), MAX(g.timestamp)), 1000),
            3
        ) AS requests_per_minute,
        COALESCE(ROUND(AVG(g.gap_ms), 2), 0.0) AS avg_request_interval_ms,
        COALESCE(
            ROUND(PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY g.gap_ms), 2),
            0.0
        ) AS p95_request_interval_ms,
        ROUND(
            0.5 * MAX(CASE WHEN g.cart_added THEN 1.0 ELSE 0.0 END)
            + 0.5 * MAX(CASE WHEN g.purchased THEN 1.0 ELSE 0.0 END),
            3
        ) AS cart_progression_ratio,
        AVG(
            CASE
                WHEN g.user_agent LIKE '%ChatGPT-User%'
                  OR g.user_agent LIKE '%PerplexityBot%'
                  OR g.user_agent LIKE '%OAI-SearchBot%'
                  OR g.user_agent LIKE '%AmazonRufus%'
                    THEN 1.0
                WHEN g.user_agent LIKE '%python-requests%'
                  OR g.user_agent LIKE '%Scrapy%'
                  OR g.user_agent LIKE '%curl/%'
                  OR g.user_agent LIKE '%Go-http-client%'
                  OR g.user_agent LIKE '%HeadlessChrome%'
                  OR g.user_agent LIKE '%Wget/%'
                    THEN -1.0
                ELSE 0.0
            END
        ) AS ua_signature_score,
        ROUND(AVG(g.payload_bytes), 1) AS avg_payload_bytes,
        ROUND(
            AVG(CASE WHEN g.endpoint LIKE '/product/%' THEN 1.0 ELSE 0.0 END),
            4
        ) AS product_endpoint_ratio,
        ROUND(
            AVG(
                CASE
                    WHEN g.endpoint LIKE '/api/v1/product/%/specs'
                      OR g.endpoint LIKE '/product/%/schema.jsonld'
                        THEN 1.0
                    ELSE 0.0
                END
            ),
            4
        ) AS structured_endpoint_ratio,
        MAX(
            CASE
                WHEN g.user_agent LIKE '%Chrome/%'
                 AND g.user_agent NOT LIKE '%HeadlessChrome%'
                 AND g.user_agent NOT LIKE '%ChatGPT-User%'
                 AND g.user_agent NOT LIKE '%PerplexityBot%'
                    THEN 1 ELSE 0
            END
        ) AS claims_browser_ua
    FROM gaps g
    GROUP BY g.session_id
)
SELECT
    sa.session_id,
    sa.traffic_type,
    sa.requests_per_minute,
    COALESCE(ec.endpoint_entropy, 0.0) AS endpoint_entropy,
    sa.avg_request_interval_ms,
    sa.p95_request_interval_ms,
    sa.cart_progression_ratio,
    sa.ua_signature_score,
    sa.event_count,
    sa.avg_payload_bytes,
    sa.product_endpoint_ratio,
    sa.structured_endpoint_ratio,
    sa.claims_browser_ua
FROM session_agg sa
INNER JOIN entropy_cte ec ON sa.session_id = ec.session_id
ORDER BY sa.session_id
"""


def extract_session_features(duckdb_path: Path | None = None) -> pd.DataFrame:
    """Query DuckDB and return one row of engineered behavioral features per session."""
    db_path = duckdb_path or get_settings().duckdb_path
    with duckdb.connect(str(db_path), read_only=True) as con:
        return con.execute(SESSION_FEATURES_SQL).fetchdf()


def _compute_metrics(
    y_true: np.ndarray,
    y_pred: np.ndarray,
    stealth_scraper_mask: np.ndarray,
) -> Dict[str, Any]:
    """Compute per-class, macro, and weighted metrics plus stealth scraper recall."""
    labels_idx = list(range(len(LABEL_CLASSES)))
    precision, recall, f1, support = precision_recall_fscore_support(
        y_true, y_pred, labels=labels_idx, zero_division=0
    )
    p_macro, r_macro, f1_macro, _ = precision_recall_fscore_support(
        y_true, y_pred, average="macro", zero_division=0
    )
    p_weighted, r_weighted, f1_weighted, _ = precision_recall_fscore_support(
        y_true, y_pred, average="weighted", zero_division=0
    )
    per_class: Dict[str, Dict[str, float]] = {}
    for idx, cls_name in enumerate(LABEL_CLASSES):
        per_class[cls_name] = {
            "precision": round(float(precision[idx]), 4),
            "recall": round(float(recall[idx]), 4),
            "f1": round(float(f1[idx]), 4),
            "support": int(support[idx]),
        }

    cm = confusion_matrix(y_true, y_pred, labels=labels_idx)
    scraper_idx = LABEL_TO_IDX["Hostile_Scraper"]
    human_idx = LABEL_TO_IDX["Human_Shopper"]

    stealth_total = int(stealth_scraper_mask.sum())
    stealth_caught = (
        int((y_pred[stealth_scraper_mask] == scraper_idx).sum())
        if stealth_total > 0
        else 0
    )
    stealth_recall = (
        round(stealth_caught / stealth_total, 4) if stealth_total > 0 else None
    )

    human_total = int((y_true == human_idx).sum())
    human_blocked = int(
        ((y_true == human_idx) & (y_pred == scraper_idx)).sum()
    )
    human_fpr = round(human_blocked / human_total, 6) if human_total > 0 else 0.0

    return {
        "accuracy": round(float(accuracy_score(y_true, y_pred)), 4),
        "macro_precision": round(float(p_macro), 4),
        "macro_recall": round(float(r_macro), 4),
        "macro_f1": round(float(f1_macro), 4),
        "weighted_precision": round(float(p_weighted), 4),
        "weighted_recall": round(float(r_weighted), 4),
        "weighted_f1": round(float(f1_weighted), 4),
        "per_class": per_class,
        "confusion_matrix": cm.tolist(),
        "label_order": list(LABEL_CLASSES),
        "stealth_scraper_support": stealth_total,
        "stealth_scraper_recall": stealth_recall,
        "human_false_positive_rate": human_fpr,
    }


def train_traffic_classifier(
    settings: Settings | None = None,
    duckdb_path: Path | None = None,
    model_path: Path | None = None,
    test_size: float = 0.25,
) -> Dict[str, Any]:
    """Train LightGBM multi-class traffic classifier and save bundle to disk."""
    cfg = settings or get_settings()
    db_path = duckdb_path or cfg.duckdb_path
    out_path = model_path or cfg.traffic_model_path

    df = extract_session_features(db_path)
    X = df[list(FEATURE_COLUMNS)].astype(np.float64)
    y = df["traffic_type"].map(LABEL_TO_IDX).to_numpy(dtype=np.int32)
    is_stealth_scraper = (
        (df["traffic_type"] == "Hostile_Scraper") & (df["claims_browser_ua"] == 1)
    ).to_numpy(dtype=bool)

    X_train, X_test, y_train, y_test, _s_train, s_test = train_test_split(
        X,
        y,
        is_stealth_scraper,
        test_size=test_size,
        random_state=cfg.random_seed,
        stratify=y,
    )

    model = LGBMClassifier(
        objective="multiclass",
        num_class=len(LABEL_CLASSES),
        n_estimators=80,
        learning_rate=0.10,
        max_depth=5,
        num_leaves=15,
        min_child_samples=15,
        subsample=0.80,
        subsample_freq=1,
        colsample_bytree=0.70,
        reg_alpha=0.1,
        reg_lambda=0.5,
        n_jobs=1,  # Faster & deterministic on ~5k session rows (no thread-spawn lag).
        random_state=cfg.random_seed,
        verbose=-1,
    )

    t0 = time.perf_counter()
    model.fit(X_train, y_train)
    train_seconds = time.perf_counter() - t0

    y_pred = np.asarray(model.predict(X_test), dtype=np.int32)
    metrics = _compute_metrics(y_test, y_pred, s_test)
    metrics["train_seconds"] = round(train_seconds, 4)
    metrics["train_sessions"] = int(len(X_train))
    metrics["test_sessions"] = int(len(X_test))

    # Measure gain-based importance normalized to sum to 1.0.
    raw_imp = model.booster_.feature_importance(importance_type="gain").astype(np.float64)
    total_imp = float(raw_imp.sum()) or 1.0
    feature_importance = {
        col: round(float(val / total_imp), 4)
        for col, val in sorted(
            zip(FEATURE_COLUMNS, raw_imp), key=lambda kv: kv[1], reverse=True
        )
    }

    bundle: Dict[str, Any] = {
        "model": model,
        "feature_columns": list(FEATURE_COLUMNS),
        "label_classes": list(LABEL_CLASSES),
        "policy_map": dict(EDGE_POLICY_MAP),
        "metrics": metrics,
        "feature_importance": feature_importance,
        "trained_at_utc": datetime.now(timezone.utc).isoformat(),
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_name(f"{out_path.name}.tmp")
    joblib.dump(bundle, tmp_path, compress=3)
    tmp_path.replace(out_path)
    return bundle


def load_or_train_classifier(
    settings: Settings | None = None,
    force_retrain: bool = False,
) -> Dict[str, Any]:
    """Load cached LightGBM model bundle from disk, training once if missing."""
    cfg = settings or get_settings()
    if cfg.traffic_model_path.exists() and not force_retrain:
        return joblib.load(cfg.traffic_model_path)
    return train_traffic_classifier(settings=cfg)


def recommend_edge_action(
    predicted_class: str,
    class_probabilities: Mapping[str, float],
    features: Mapping[str, float],
    low_confidence_threshold: float = 0.55,
) -> Dict[str, Any]:
    """Convert model prediction + probabilities into a safe edge routing decision."""
    confidence = float(class_probabilities.get(predicted_class, 0.0))
    rpm = float(features.get("requests_per_minute", 0.0))
    interval_ms = float(features.get("avg_request_interval_ms", 0.0))
    cart_ratio = float(features.get("cart_progression_ratio", 0.0))
    structured_ratio = float(features.get("structured_endpoint_ratio", 0.0))

    action = EDGE_POLICY_MAP[predicted_class]
    safeguard_triggered = False

    # Fail-open safeguard: never block an uncertain session with real cart intent.
    if (
        action == "TARPIT_OR_BLOCK_SCRAPER"
        and confidence < low_confidence_threshold
        and cart_ratio > 0.0
    ):
        action = "ALLOW_HUMAN"
        safeguard_triggered = True
        reason = (
            f"Fail-open safeguard applied: low scraper confidence ({confidence:.2f}) "
            f"with cart progression ({cart_ratio:.2f})."
        )
    elif action == "TARPIT_OR_BLOCK_SCRAPER":
        reason = (
            f"High-velocity scraping behavior detected "
            f"({rpm:.0f} req/min, avg gap {interval_ms:.0f} ms, cart ratio {cart_ratio:.2f})."
        )
    elif action == "SERVE_FAST_LLM_JSON_FEED":
        reason = (
            f"Verified friendly AI shopping agent "
            f"(structured endpoints {structured_ratio:.0%}, confidence {confidence:.2f}); "
            "route to lean JSON-LD/specs feed."
        )
    else:
        reason = (
            f"Organic human browsing pattern "
            f"(avg gap {interval_ms:.0f} ms, {rpm:.1f} req/min, confidence {confidence:.2f})."
        )

    return {
        "predicted_class": predicted_class,
        "recommended_action": action,
        "risk_tier": RISK_TIER_MAP[action],
        "confidence": round(confidence, 4),
        "safeguard_triggered": safeguard_triggered,
        "reason": reason,
    }


def predict_session_policy(
    features: Mapping[str, float],
    bundle: Mapping[str, Any] | None = None,
) -> Dict[str, Any]:
    """Classify a single session feature dict and return edge action recommendation."""
    art = bundle if bundle is not None else load_or_train_classifier()
    cols: List[str] = art["feature_columns"]
    row = pd.DataFrame(
        [[float(features.get(col, 0.0)) for col in cols]],
        columns=cols,
    )
    probs = art["model"].predict_proba(row)[0]
    label_classes: List[str] = art["label_classes"]
    prob_map = {lbl: round(float(p), 4) for lbl, p in zip(label_classes, probs)}
    pred_idx = int(np.argmax(probs))
    pred_class = label_classes[pred_idx]

    decision = recommend_edge_action(pred_class, prob_map, features)
    decision["probabilities"] = prob_map
    return decision


def score_sessions_dataframe(
    sessions_df: pd.DataFrame,
    bundle: Mapping[str, Any] | None = None,
) -> pd.DataFrame:
    """Batch-classify a session feature DataFrame and attach edge action columns."""
    art = bundle if bundle is not None else load_or_train_classifier()
    cols: List[str] = art["feature_columns"]
    label_classes: List[str] = art["label_classes"]

    X = sessions_df[cols].astype(np.float64)
    proba = art["model"].predict_proba(X)
    pred_indices = np.argmax(proba, axis=1)

    actions: List[str] = []
    risk_tiers: List[str] = []
    reasons: List[str] = []
    confidences: List[float] = []
    pred_classes: List[str] = []

    for row_idx, cls_idx in enumerate(pred_indices):
        cls_name = label_classes[int(cls_idx)]
        prob_map = {lbl: float(proba[row_idx, j]) for j, lbl in enumerate(label_classes)}
        feat_map = {
            "requests_per_minute": float(X.iat[row_idx, cols.index("requests_per_minute")]),
            "avg_request_interval_ms": float(X.iat[row_idx, cols.index("avg_request_interval_ms")]),
            "cart_progression_ratio": float(X.iat[row_idx, cols.index("cart_progression_ratio")]),
            "structured_endpoint_ratio": float(
                X.iat[row_idx, cols.index("structured_endpoint_ratio")]
            ),
        }
        decision = recommend_edge_action(cls_name, prob_map, feat_map)
        pred_classes.append(cls_name)
        actions.append(decision["recommended_action"])
        risk_tiers.append(decision["risk_tier"])
        reasons.append(decision["reason"])
        confidences.append(decision["confidence"])

    out = sessions_df.copy()
    out["predicted_class"] = pred_classes
    out["confidence"] = confidences
    out["recommended_action"] = actions
    out["risk_tier"] = risk_tiers
    out["decision_reason"] = reasons
    return out


def main() -> None:
    bundle = train_traffic_classifier()
    m = bundle["metrics"]
    print(f"Model saved: {get_settings().traffic_model_path}")
    print(
        f"Trained on {m['train_sessions']} sessions in {m['train_seconds']:.3f}s "
        f"(test: {m['test_sessions']})"
    )
    print(
        f"Accuracy: {m['accuracy']:.4f} | Macro P/R/F1: "
        f"{m['macro_precision']:.4f} / {m['macro_recall']:.4f} / {m['macro_f1']:.4f}"
    )
    print(
        f"Stealth UA-spoofed scraper recall: {m['stealth_scraper_recall']} "
        f"(n={m['stealth_scraper_support']}) | Human FPR: {m['human_false_positive_rate']:.4%}"
    )
    for cls_name, cls_m in m["per_class"].items():
        print(
            f"  {cls_name:18s} -> P={cls_m['precision']:.4f} "
            f"R={cls_m['recall']:.4f} F1={cls_m['f1']:.4f} "
            f"(n={cls_m['support']}) -> {EDGE_POLICY_MAP[cls_name]}"
        )


if __name__ == "__main__":
    main()
