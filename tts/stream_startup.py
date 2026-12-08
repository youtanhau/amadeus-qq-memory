"""Initial PCM cover for one continuous local utterance, without splitting text."""
from dataclasses import dataclass


@dataclass
class StreamStartupBuffer:
    minimum_seconds: float = 2.4
    seconds: float = 0.0
    first_seconds: float = 0.0
    first_ready_at: float | None = None

    def add(self, seconds: float, now: float) -> bool:
        if self.first_ready_at is None:
            self.first_ready_at = now
            self.first_seconds = seconds
        self.seconds += seconds
        # Semantic generation is front-loaded. Judge the subsequent PCM
        # producer, with 25% headroom, rather than penalizing that initial wait.
        produced_since_first = self.seconds - self.first_seconds
        elapsed = now - self.first_ready_at
        return (self.seconds >= self.minimum_seconds
                and produced_since_first > 0
                and produced_since_first >= elapsed * 1.25)
