"""Single-arm policy providers. Observations and actions use task-frame xyz, xyzw, opening."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Prediction:
    actions: list[list[float]]
    predicted_image: str | None
    request_id: str
    model_image: str | None = None
    prediction_status: str = ''
    prediction_offset_s: float | None = None
    raw_actions: list[list[float]] | None = None
    mapping_error: str = ''
    mapping_note: str = ''


class HistorySession:
    """Providers requiring a history of wrist observations."""

    def capture(self, hardware, stable_wrist, cancel):
        """Return measured FR3 feedback, model state, preview JPEG and image groups."""
        raise NotImplementedError


class PolicySession(Protocol):
    def infer(self, state: list[float], images: bytes | list[dict], instruction: str) -> Prediction: ...
    def report(self, executed_steps: int, status: str) -> None: ...
    def close(self, reason: str = 'stopped') -> None: ...


class ModelProvider(Protocol):
    def models(self) -> list[dict]: ...
    def open(self, model_id: str) -> PolicySession: ...
