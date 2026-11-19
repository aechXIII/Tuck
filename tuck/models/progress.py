from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class EncodeStage(Enum):
    PREPARING = "preparing"
    # Motionade's frames, made before the encode; it counts as one more pass on the bar
    FRAMES = "frames"
    PROBING = "probing"
    ENCODING = "encoding"
    COPYING = "copying"
    JOINING = "joining"
    ENCODING_EDGES = "encoding_edges"
    PASS_1 = "pass_1"
    PASS_2 = "pass_2"
    RETRYING = "retrying"
    VERIFYING = "verifying"
    # the finished file is being moved into place; its length depends on the drive, not the video
    SAVING = "saving"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class EncodeProgress:
    percent: float = 0.0
    stage: EncodeStage = EncodeStage.PREPARING
    current_time: float = 0.0
    duration: float = 0.0
    speed: float | None = None
    # pictures a second while frames are blended, for comparing with other blending tools
    fps: float | None = None
    eta_seconds: float | None = None
    pass_number: int | None = None
    total_passes: int | None = None
    retry_number: int | None = None
    max_retries: int | None = None
    message: str = ""
    indeterminate: bool = False
    # how many equal parts the export bar shows: the encode's passes, and Motionade's frames
    segments: int | None = None

    def to_dict(self) -> dict:
        return {
            "percent": round(float(self.percent), 1),
            "indeterminate": self.indeterminate,
            "stage": self.stage.value,
            "current_time": round(float(self.current_time), 3),
            "duration": round(float(self.duration), 3),
            "speed": round(float(self.speed), 2) if self.speed is not None else None,
            "fps": round(float(self.fps), 1) if self.fps is not None else None,
            "eta_seconds": round(float(self.eta_seconds), 1)
            if self.eta_seconds is not None
            else None,
            "pass_number": self.pass_number,
            "total_passes": self.total_passes,
            "retry_number": self.retry_number,
            "max_retries": self.max_retries,
            "message": self.message,
            "segments": self.segments,
            "status_text": self.status_text(),
        }

    def status_text(self) -> str:
        stage = self.stage
        if stage == EncodeStage.PREPARING:
            return self.message or "Preparing"
        if stage == EncodeStage.FRAMES:
            return "Making frames"
        if stage == EncodeStage.PROBING:
            return "Probing"
        if stage == EncodeStage.PASS_1:
            total = self.total_passes or 2
            return f"Pass 1 of {total}"
        if stage == EncodeStage.PASS_2:
            total = self.total_passes or 2
            return f"Pass 2 of {total}"
        if stage == EncodeStage.RETRYING:
            parts = ["Retrying"]
            if self.retry_number is not None and self.max_retries is not None:
                parts.append(f"Attempt {self.retry_number} of {self.max_retries}")
            if self.message:
                parts.append(self.message)
            return " · ".join(parts)
        if stage == EncodeStage.VERIFYING:
            return self.message or "Checking output"
        if stage == EncodeStage.ENCODING_EDGES:
            return "Encoding cut edges"
        if stage == EncodeStage.SAVING:
            return "Saving file"
        if stage == EncodeStage.COMPLETED:
            return "Completed"
        if stage == EncodeStage.FAILED:
            return "Failed"
        if stage == EncodeStage.CANCELLED:
            return "Canceled"
        if stage == EncodeStage.ENCODING:
            if self.pass_number and self.total_passes and self.total_passes > 1:
                return f"Pass {self.pass_number} of {self.total_passes}"
            return "Encoding"
        return stage.value.replace("_", " ").title()
