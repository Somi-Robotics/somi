from dataclasses import dataclass, field
from typing import Any


@dataclass
class ReplayResult:
    hit: bool
    steps_executed: int = 0
    elapsed_s: float = 0.0
    llm_calls: int = 0
    reason: str = ""
    results: list[dict[str, Any]] = field(default_factory=list)

    def feedback(self) -> str:
        if not self.results:
            return ""
        return (
            f"Replay stopped: {self.reason}. Already executed: {self.results}. "
            "Inspect current state before replanning. Do not repeat completed actions."
        )
