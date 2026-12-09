"""OpenCV perspective-warped reference-diff detector for P1S build plate & visibility."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import cv2
import numpy as np


@dataclass
class BedClearResult:
    is_clear: Optional[bool]
    bed_visible: Optional[bool]
    changed_ratio: float
    calibrated: bool
    back_wall_calibrated: bool
    message: str


class BedClearDetector:
    """Warps a 4-corner build-plate polygon to a 320x320 top-down view and compares to references."""

    WARP_SIZE = 320

    def __init__(
        self,
        reference_path: str | Path,
        back_wall_path: Optional[str | Path] = None,
        roi: tuple[float, float, float, float] = (0.15, 0.32, 0.85, 0.90),
        polygon: Optional[list[tuple[float, float]]] = None,
        diff_threshold: float = 0.015,
    ) -> None:
        self.reference_path = Path(reference_path)
        self.back_wall_path = Path(back_wall_path) if back_wall_path else None
        self.roi = roi
        self.polygon = polygon if (polygon and len(polygon) == 4) else None
        self.diff_threshold = diff_threshold
        self._ref_frame: Optional[np.ndarray] = None
        self._back_wall_frame: Optional[np.ndarray] = None
        self._load_references()

    @property
    def calibrated(self) -> bool:
        return self._ref_frame is not None

    @property
    def back_wall_calibrated(self) -> bool:
        return self._back_wall_frame is not None

    def get_active_polygon(self) -> list[tuple[float, float]]:
        if self.polygon and len(self.polygon) == 4:
            return self.polygon
        x1, y1, x2, y2 = self.roi
        return [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]

    def set_polygon(self, points: list[tuple[float, float]]) -> None:
        if len(points) != 4:
            raise ValueError("Bed polygon must have exactly 4 [x, y] corners")
        self.polygon = [(float(x), float(y)) for x, y in points]

    def _load_references(self) -> None:
        if self.reference_path.exists():
            img = cv2.imread(str(self.reference_path))
            if img is not None:
                self._ref_frame = img
        if self.back_wall_path and self.back_wall_path.exists():
            wall = cv2.imread(str(self.back_wall_path))
            if wall is not None:
                self._back_wall_frame = wall

    def calibrate(self, frame: np.ndarray) -> None:
        self.reference_path.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(self.reference_path), frame)
        self._ref_frame = frame.copy()

    def calibrate_back_wall(self, frame: np.ndarray) -> None:
        if self.back_wall_path is None:
            raise ValueError("back_wall_path is not configured")
        self.back_wall_path.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(self.back_wall_path), frame)
        self._back_wall_frame = frame.copy()

    def _warp_bed(self, frame: np.ndarray) -> np.ndarray:
        h, w = frame.shape[:2]
        poly = self.get_active_polygon()
        src = np.array([[p[0] * w, p[1] * h] for p in poly], dtype=np.float32)
        s = float(self.WARP_SIZE - 1)
        dst = np.array([[0.0, 0.0], [s, 0.0], [s, s], [0.0, s]], dtype=np.float32)
        matrix = cv2.getPerspectiveTransform(src, dst)
        warped = cv2.warpPerspective(frame, matrix, (self.WARP_SIZE, self.WARP_SIZE))
        gray = cv2.cvtColor(warped, cv2.COLOR_BGR2GRAY)
        return cv2.GaussianBlur(gray, (5, 5), 0).astype(np.float32)

    def _diff_ratio(self, ref_frame: np.ndarray, cur_frame: np.ndarray) -> float:
        ref_proc = self._warp_bed(ref_frame)
        cur_proc = self._warp_bed(cur_frame)

        # Shift by median brightness so global room-light changes cancel out without squashing object contrast
        median_delta = float(np.median(ref_proc)) - float(np.median(cur_proc))
        cur_norm = np.clip(cur_proc + median_delta, 0, 255).astype(np.uint8)
        ref_u8 = np.clip(ref_proc, 0, 255).astype(np.uint8)

        diff = cv2.absdiff(ref_u8, cur_norm)
        _, mask = cv2.threshold(diff, 28, 255, cv2.THRESH_BINARY)
        kernel = np.ones((3, 3), np.uint8)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
        return float(np.count_nonzero(mask)) / float(mask.size)

    def check(self, frame: np.ndarray) -> BedClearResult:
        if self._ref_frame is None:
            return BedClearResult(
                is_clear=None,
                bed_visible=None,
                changed_ratio=0.0,
                calibrated=False,
                back_wall_calibrated=self.back_wall_calibrated,
                message="Empty bed not calibrated yet",
            )

        empty_diff = self._diff_ratio(self._ref_frame, frame)

        # Check if the bed is lowered out of view (camera sees the back wall instead of the bed)
        if self._back_wall_frame is not None:
            wall_diff = self._diff_ratio(self._back_wall_frame, frame)
            if wall_diff <= self.diff_threshold and wall_diff < empty_diff:
                return BedClearResult(
                    is_clear=None,
                    bed_visible=False,
                    changed_ratio=round(wall_diff, 4),
                    calibrated=True,
                    back_wall_calibrated=True,
                    message="Bed too low / out of view (back wall detected)",
                )

        is_clear = empty_diff <= self.diff_threshold
        return BedClearResult(
            is_clear=is_clear,
            bed_visible=True,
            changed_ratio=round(empty_diff, 4),
            calibrated=True,
            back_wall_calibrated=self.back_wall_calibrated,
            message="Bed is clear" if is_clear else "Object detected on print bed",
        )
