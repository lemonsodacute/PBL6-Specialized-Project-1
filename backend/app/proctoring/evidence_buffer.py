"""Bounded, attempt-local samples for delayed gaze-window alerts."""
from collections import deque
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class EvidenceFrame:
    content: bytes
    occurred_at: datetime
    directions: tuple = ()
    bounding_boxes: tuple = ()


class GazeEvidenceBuffer:
    def __init__(self):
        self.samples = deque()
        self.previous = frozenset()

    def observe(self, frame, directions, *, valid):
        labels = frozenset(directions) if valid else frozenset()
        stamp = frame.occurred_at
        if self.samples and stamp <= self.samples[-1].occurred_at:
            self.samples.clear()
        while self.samples and (stamp-self.samples[0].occurred_at).total_seconds() > 30:
            self.samples.popleft()
        if labels and (labels != self.previous or not self.samples
                       or (stamp-self.samples[-1].occurred_at).total_seconds() >= 1):
            self.samples.append(EvidenceFrame(frame.content, stamp, tuple(sorted(labels))))
            while len(self.samples) > 12 or sum(len(item.content) for item in self.samples) > 2*1024*1024:
                self.samples.popleft()
        self.previous = labels

    def select(self, stamp, limit=6, intervals=None):
        samples = [item for item in self.samples if 0 <= (stamp-item.occurred_at).total_seconds() <= 30]
        if intervals is not None:
            samples = [item for item in samples if any(
                start-1e-6 <= item.occurred_at.timestamp() <= end+1e-6 and set(item.directions) & labels
                for start, end, labels in intervals)]
        if len(samples) <= limit:
            return samples
        return [samples[round(i*(len(samples)-1)/(limit-1))] for i in range(limit)]
