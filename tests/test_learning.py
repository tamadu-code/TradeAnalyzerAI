from __future__ import annotations

from pathlib import Path

from src.config import load_config
from src.learning.analyzer import analyze_trades
from src.learning.autolearn import AutonomousLearner


def test_pattern_analyzer_separates_working_and_failing() -> None:
    trades = [
        # 5 winning R_25 LONG trades in London session
        *[{"symbol": "R_25", "direction": "LONG", "pnl": 20.0, "r_multiple": 2.0, "won": True, "entry_hour": 8, "grade_aplus": True, "is_equal_zone": True, "has_fvg": True} for _ in range(5)],
        # 5 losing R_10 SHORT trades in Late Night session
        *[{"symbol": "R_10", "direction": "SHORT", "pnl": -10.0, "r_multiple": -1.0, "won": False, "entry_hour": 2, "grade_aplus": False, "is_equal_zone": False, "has_fvg": False} for _ in range(5)],
    ]
    report = analyze_trades(trades)
    assert report["total_analyzed"] == 10
    assert report["overall_win_rate"] == 50.0
    assert any("R_25" in item["pattern"] for item in report["whats_working"])
    assert any("R_10" in item["pattern"] for item in report["whats_failing"])


def test_autonomous_learner_never_modifies_layer3_risk(tmp_path: Path) -> None:
    cfg = load_config("config/default_strategy.yaml")
    learner = AutonomousLearner(state_path=tmp_path / "learned.json")
    learner.profiles["R_25"] = {
        "entry_mode": "LIMIT_RETRACE",
        "use_h1_ema_filter": True,
        "min_confluence_score": 40,  # Out-of-bounds low -> must be clamped to >= 70
        "tp1_r": 1.0,
        "tp2_r": 2.0,
        "active": True,
    }
    patched = learner.apply_profile_to_config(cfg, "R_25")
    assert patched.lsf.min_confluence_score == 70
    assert patched.risk == cfg.risk  # Layer 3 Risk Guardian is strictly immutable
