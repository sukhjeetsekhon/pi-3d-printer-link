"""Local ONNX spaghetti/failure detector with rolling confidence window."""

from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import cv2
import numpy as np

logger = logging.getLogger(__name__)


@dataclass
class SpaghettiResult:
    score: float
    rolling_avg: float
    stage: str  # "ok" | "warn" | "pause"
    model_loaded: bool


class SpaghettiDetector:
    """Runs local ONNX inference on camera frames and applies rolling-window hysteresis."""

    def __init__(
        self,
        model_path: str | Path,
        window_size: int = 5,
        warn_threshold: float = 0.55,
        pause_threshold: float = 0.80,
    ) -> None:
        self.model_path = Path(model_path)
        self.window_size = max(1, window_size)
        self.warn_threshold = warn_threshold
        self.pause_threshold = pause_threshold
        self._scores: deque[float] = deque(maxlen=self.window_size)
        self._session = None
        self._input_name: Optional[str] = None
        self._input_shape: Optional[list] = None
        self._load_model()

    @property
    def model_loaded(self) -> bool:
        return self._session is not None

    def _load_model(self) -> None:
        if not self.model_path.exists():
            logger.info("ONNX spaghetti model not found at %s (ML detection disabled until model is added).", self.model_path)
            return
        try:
            import onnxruntime as ort

            self._session = ort.InferenceSession(str(self.model_path), providers=["CPUExecutionProvider"])
            inp = self._session.get_inputs()[0]
            self._input_name = inp.name
            self._input_shape = inp.shape
            logger.info("Loaded ONNX spaghetti model %s (input=%s %s)", self.model_path, self._input_name, self._input_shape)
        except Exception as exc:
            logger.error("Failed to load ONNX model %s: %s", self.model_path, exc)
            self._session = None

    def reset(self) -> None:
        self._scores.clear()

    def evaluate_score(self, score: float) -> SpaghettiResult:
        clamped = max(0.0, min(1.0, float(score)))
        self._scores.append(clamped)
        rolling_avg = sum(self._scores) / len(self._scores)

        min_samples_for_pause = min(3, self.window_size)
        if len(self._scores) >= min_samples_for_pause and rolling_avg >= self.pause_threshold:
            stage = "pause"
        elif rolling_avg >= self.warn_threshold:
            stage = "warn"
        else:
            stage = "ok"

        return SpaghettiResult(
            score=round(clamped, 4),
            rolling_avg=round(rolling_avg, 4),
            stage=stage,
            model_loaded=self.model_loaded,
        )

    def _prepare_input(self, frame: np.ndarray) -> np.ndarray:
        shape = self._input_shape or [1, 3, 224, 224]
        # Detect NCHW ([B, 3, H, W]) vs NHWC ([B, H, W, 3])
        if len(shape) == 4 and shape[1] == 3:
            h = int(shape[2]) if isinstance(shape[2], int) else 224
            w = int(shape[3]) if isinstance(shape[3], int) else 224
            resized = cv2.resize(frame, (w, h))
            rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
            chw = np.transpose(rgb, (2, 0, 1))
            return np.expand_dims(chw, axis=0)

        h = int(shape[1]) if len(shape) == 4 and isinstance(shape[1], int) else 224
        w = int(shape[2]) if len(shape) == 4 and isinstance(shape[2], int) else 224
        resized = cv2.resize(frame, (w, h))
        rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        return np.expand_dims(rgb, axis=0)

    @staticmethod
    def extract_probability(outputs: list) -> float:
        """Extracts max failure probability from classifier or YOLO object-detection ONNX outputs."""
        arr = np.asarray(outputs[0], dtype=np.float32)

        # Case 1: 3D YOLO tensor [1, A, B]
        if arr.ndim == 3 and arr.shape[0] == 1:
            mat = arr[0]
            a, b = mat.shape
            if a == 0 or b == 0:
                return 0.0
            # YOLOv8 transposed [4+C, N] where N > 4+C
            if a in (5, 6, 7, 8) and b > a:
                cls_scores = mat[4:, :]
                val = float(np.max(cls_scores))
                return val if 0.0 <= val <= 1.0 else float(1.0 / (1.0 + np.exp(-val)))
            # YOLOv5 [N, 5+C] or post-NMS [N, 6]
            if b >= 5:
                obj = mat[:, 4]
                if b == 6 and np.all(np.isin(mat[:, 5], [0, 1, 2, 3, 4])):
                    return float(np.clip(np.max(obj), 0.0, 1.0))
                if b > 5:
                    cls_max = np.max(mat[:, 5:], axis=1)
                    return float(np.clip(np.max(obj * cls_max), 0.0, 1.0))
                return float(np.clip(np.max(obj), 0.0, 1.0))

        # Case 2: 2D post-NMS [N, 6] ([x1, y1, x2, y2, conf, cls])
        if arr.ndim == 2 and arr.shape[0] > 1 and arr.shape[1] == 6:
            return float(np.clip(np.max(arr[:, 4]), 0.0, 1.0))

        # Case 3: 1D / [1, 1] / [1, 2+] classifier logits or probabilities
        raw = arr.flatten()
        if raw.size == 1:
            val = float(raw[0])
            return val if 0.0 <= val <= 1.0 else float(1.0 / (1.0 + np.exp(-val)))
        if raw.size >= 2:
            if np.all((raw >= 0.0) & (raw <= 1.0)) and abs(float(np.sum(raw)) - 1.0) < 1e-3:
                return float(raw[1])
            exps = np.exp(raw - np.max(raw))
            probs = exps / np.sum(exps)
            return float(probs[1])
        return 0.0

    def check(self, frame: np.ndarray) -> SpaghettiResult:
        if self._session is None or self._input_name is None:
            return SpaghettiResult(score=0.0, rolling_avg=0.0, stage="ok", model_loaded=False)

        tensor = self._prepare_input(frame)
        outputs = self._session.run(None, {self._input_name: tensor})
        prob = self.extract_probability(outputs)
        return self.evaluate_score(prob)
