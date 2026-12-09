"""OpenCV reference-diff detector for verifying whether the P1S build plate is clear."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import cv2
import numpy as np


@dataclass
class BedClearResult:
    is_clear: Optional[bool]
    changed_ratio: float
    calibrated: bool
    message: str


class BedClearDetector:
    """Compares a camera frame's bed ROI against a saved empty-bed reference image."""

    def __init__(
        self,
        reference_path: str | Path,
        roi: tuple[float, float, float, float] = (0.15, 0.32, 0.85, 0.90),
        diff_threshold: float = 0.015,
    ) -> None:
        self.reference_path = Path(reference_path)
        self.roi = roi
        self.diff_threshold = diff_threshold
        self._ref_frame: Optional[np.ndarray] = None
        self._load_reference()

    @property
    def calibrated(self) -> bool:
        return self._ref_frame is not None

    def _load_reference(self) -> None:
        if self.reference_path.exists():
            img = cv2.imread(str(self.reference_path))
            if img is not None:
                self._ref_frame = img

    def calibrate(self, frame: np.ndarray) -> None:
        self.reference_path.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(self.reference_path), frame)
        self._ref_frame = frame.copy()

    def _preprocess_roi(self, frame: np.ndarray) -> np.ndarray:
        h, w = frame.shape[:2]
        x1 = max(0, min(w - 1, int(self.roi[0] * w)))
        y1 = max(0, min(h - 1, int(self.roi[1] * h)))
        x2 = max(x1 + 1, min(w, int(self.roi[2] * w)))
        y2 = max(y1 + 1, min(h, int(self.roi[3] * h)))

        crop = frame[y1:y2, x1:x2]
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        return cv2.GaussianBlur(gray, (5, 5), 0).astype(np.float32)

    def check(self, frame: np.ndarray) -> BedClearResult:
        if self._ref_frame is None:
            return BedClearResult(
                is_clear=None,
                changed_ratio=0.0,
                calibrated=False,
                message="Empty bed not calibrated yet",
            )

        ref_proc = self._preprocess_roi(self._ref_frame)
        cur_proc = self._preprocess_roi(frame)
        if ref_proc.shape != cur_proc.shape:
            cur_proc = cv2.resize(cur_proc, (ref_proc.shape[1], ref_proc.shape[0]))

        # Shift by median brightness so global room-light changes cancel out without squashing object contrast
        median_delta = float(np.median(ref_proc)) - float(np.median(cur_proc))
        cur_norm = np.clip(cur_proc + median_delta, 0, 255).astype(np.uint8)
        ref_u8 = np.clip(ref_proc, 0, 255).astype(np.uint8)

        diff = cv2.absdiff(ref_u8, cur_norm)
        _, mask = cv2.threshold(diff, 28, 255, cv2.THRESH_BINARY)
        kernel = np.ones((3, 3), np.uint8)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
        changed_ratio = float(np.count_nonzero(mask)) / float(mask.size)
        is_clear = changed_ratio <= self.diff_threshold

        return BedClearResult(
            is_clear=is_clear,
            changed_ratio=round(changed_ratio, 4),
            calibrated=True,
            message="Bed is clear" if is_clear else "Object detected on print bed",
        )
