from __future__ import annotations

import io
from dataclasses import dataclass, field

import numpy as np
from PIL import Image


@dataclass
class Node:
    """One accessibility-tree element (real AX on macOS, widget list in the sim)."""
    label: str
    kind: str
    box: tuple[float, float, float, float]  # x0, y0, x1, y1 in env pixels
    enabled: bool = True

    @property
    def center(self) -> tuple[float, float]:
        return ((self.box[0] + self.box[2]) / 2, (self.box[1] + self.box[3]) / 2)


@dataclass
class Frame:
    id: int
    t: float  # perf_counter seconds when captured
    image: Image.Image
    scene: list[Node] | None = None  # ground truth, ONLY read by the simulated model
    _gray: np.ndarray | None = field(default=None, repr=False)
    _small: np.ndarray | None = field(default=None, repr=False)

    @property
    def size(self) -> tuple[int, int]:
        return self.image.size

    def gray(self) -> np.ndarray:
        if self._gray is None:
            self._gray = np.asarray(self.image.convert("L"))
        return self._gray

    def small(self) -> np.ndarray:
        if self._small is None:
            self._small = np.asarray(
                self.image.convert("L").resize((64, 40), Image.BILINEAR), dtype=np.float32
            )
        return self._small

    def crop_gray(self, cx: float, cy: float, r: int = 36) -> np.ndarray:
        g = self.gray()
        h, w = g.shape
        x0, x1 = int(max(0, cx - r)), int(min(w, cx + r))
        y0, y1 = int(max(0, cy - r)), int(min(h, cy + r))
        return g[y0:y1, x0:x1].astype(np.float32)

    def jpeg(self, scale: float = 1.0, quality: int = 70) -> bytes:
        img = self.image
        if scale != 1.0:
            img = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))), Image.BILINEAR)
        buf = io.BytesIO()
        img.convert("RGB").save(buf, "JPEG", quality=quality)
        return buf.getvalue()


@dataclass
class ExecResult:
    ok: bool
    hit: str | None = None  # widget id/label that received the click, if any
    detail: str = ""
