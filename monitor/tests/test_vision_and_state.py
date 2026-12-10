"""Unit tests for spaghetti rolling hysteresis, ONNX output parsing, and ready_to_remove."""

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pi_link_monitor.p1s_client import PrinterTelemetry
from pi_link_monitor.queue import PrintQueue
from pi_link_monitor.vision.spaghetti import SpaghettiDetector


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


def test_yolo_and_classifier_output_parsing() -> None:
    # YOLOv5 [1, N, 6]
    yolo_v5 = np.zeros((1, 10, 6), dtype=np.float32)
    yolo_v5[0, 3, 4] = 0.90
    yolo_v5[0, 3, 5] = 0.80
    assert abs(SpaghettiDetector.extract_probability([yolo_v5]) - 0.72) < 1e-5

    # YOLOv8 [1, 5, N]
    yolo_v8 = np.zeros((1, 5, 20), dtype=np.float32)
    yolo_v8[0, 4, 7] = 0.85
    assert abs(SpaghettiDetector.extract_probability([yolo_v8]) - 0.85) < 1e-5

    # Binary classifier [1, 2]
    cls_out = np.array([[0.2, 0.8]], dtype=np.float32)
    assert abs(SpaghettiDetector.extract_probability([cls_out]) - 0.8) < 1e-5


def test_print_queue_lifecycle(tmp_path: Path) -> None:
    q = PrintQueue(tmp_path / "queue.db", tmp_path / "files")
    j1 = q.enqueue("Alice", "benchy.gcode.3mf", b"3mf-data-1")
    j2 = q.enqueue(
        "Bob",
        "bracket.gcode.3mf",
        b"3mf-data-2",
        use_ams=False,
        bed_leveling=False,
        timelapse=True,
        plate=2,
    )

    assert j1["use_ams"] == 1 and j1["bed_leveling"] == 1 and j1["timelapse"] == 0 and j1["plate"] == 1
    assert j2["use_ams"] == 0 and j2["bed_leveling"] == 0 and j2["timelapse"] == 1 and j2["plate"] == 2

    assert q.next_queued()["id"] == j1["id"]

    # Move Bob's job up ahead of Alice
    assert q.move_job(j2["id"], "up") is True
    assert q.next_queued()["id"] == j2["id"]

    # Mark Bob's job printing & completed
    q.mark_status(j2["id"], "printing")
    assert q.active_printing_job()["id"] == j2["id"]
    assert q.delete_job(j2["id"]) is False  # Cannot delete while printing

    q.mark_status(j2["id"], "completed")
    assert q.next_queued()["id"] == j1["id"]
    assert q.delete_job(j1["id"]) is True
    assert q.next_queued() is None
