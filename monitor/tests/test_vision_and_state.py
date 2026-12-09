"""Unit tests for bed-clear detection, spaghetti rolling hysteresis, and ready_to_remove."""

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pi_link_monitor.p1s_client import PrinterTelemetry
from pi_link_monitor.vision.bed_clear import BedClearDetector
from pi_link_monitor.vision.spaghetti import SpaghettiDetector


def _make_bed_frame(with_object: bool = False) -> np.ndarray:
    img = np.full((360, 640, 3), 45, dtype=np.uint8)
    # Draw subtle build plate grid lines
    for x in range(100, 540, 40):
        img[100:320, x : x + 2] = 75
    if with_object:
        # Place a bright printed part in the middle of the bed ROI
        img[160:240, 260:380] = 220
    return img


def test_bed_clear_detector(tmp_path: Path) -> None:
    ref_path = tmp_path / "empty_bed.jpg"
    detector = BedClearDetector(reference_path=ref_path, diff_threshold=0.05)

    empty = _make_bed_frame(with_object=False)
    uncal = detector.check(empty)
    assert uncal.calibrated is False
    assert uncal.is_clear is None

    detector.calibrate(empty)
    clear_res = detector.check(empty)
    assert clear_res.calibrated is True
    assert clear_res.is_clear is True

    occupied = _make_bed_frame(with_object=True)
    occ_res = detector.check(occupied)
    assert occ_res.is_clear is False
    assert occ_res.changed_ratio > 0.05


def test_spaghetti_rolling_window_and_stages(tmp_path: Path) -> None:
    detector = SpaghettiDetector(
        model_path=tmp_path / "missing.onnx",
        window_size=4,
        warn_threshold=0.55,
        pause_threshold=0.80,
    )
    assert detector.model_loaded is False

    # Single spike should not immediately trigger pause (needs >=3 samples)
    r1 = detector.evaluate_score(0.95)
    assert r1.stage == "warn"

    r2 = detector.evaluate_score(0.95)
    assert r2.stage == "warn"

    # Third consecutive high score crosses rolling >= 0.80 -> pause
    r3 = detector.evaluate_score(0.95)
    assert r3.stage == "pause"

    detector.reset()
    r_ok = detector.evaluate_score(0.10)
    assert r_ok.stage == "ok"


def test_ready_to_remove() -> None:
    t = PrinterTelemetry(gcode_state="RUNNING", bed_temper=60.0)
    assert t.is_ready_to_remove(32.0) is False

    t.gcode_state = "FINISH"
    assert t.is_ready_to_remove(32.0) is False

    t.bed_temper = 31.5
    assert t.is_ready_to_remove(32.0) is True
