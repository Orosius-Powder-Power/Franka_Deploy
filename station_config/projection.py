"""FR3 wrist projection in zero-based pixel centres. Not an OpenCV distortion model."""
from dataclasses import dataclass, replace
import math


@dataclass(frozen=True)
class Axis7t:
    """Seventh-order, axis-specific angular projection with tangential terms."""

    fx: float
    fy: float
    cx: float
    cy: float
    a: float
    b: float
    c: float
    d: float
    e: float
    f: float
    p1: float
    p2: float
    g: float
    h: float

    @property
    def K_px(self):
        return ((self.fx, 0, self.cx), (0, self.fy, self.cy), (0, 0, 1))

    def rotated_180(self, width, height):
        """Rotate the image and the optical X/Y axes together."""
        return replace(self, cx=width - 1 - self.cx, cy=height - 1 - self.cy,
                       p1=-self.p1, p2=-self.p2)

    def project(self, X, Y, Z):
        """Project a point in this profile's optical frame (right, down, forward)."""
        if not all(map(math.isfinite, (X, Y, Z))) or Z <= 0:
            raise ValueError('Expected finite camera coordinates with positive depth')
        radius = math.hypot(X, Y)
        if radius == 0:
            return self.cx, self.cy
        scale = math.atan2(radius, Z) / radius
        x, y = X * scale, Y * scale
        xx, yy = x * x, y * y
        s = xx + yy
        dx = x * (1 + self.a * xx + self.b * yy + self.e * s**2 + self.g * s**3)
        dy = y * (1 + self.c * xx + self.d * yy + self.f * s**2 + self.h * s**3)
        dx += 2 * self.p1 * x * y + self.p2 * (s + 2 * xx)
        dy += self.p1 * (s + 2 * yy) + 2 * self.p2 * x * y
        return self.cx + self.fx * dx, self.cy + self.fy * dy
