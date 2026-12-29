"""One update per recorded transition, in supplied order."""

from typing import Any

from somi.plugins.learning.qtable import Batch, candidate, parse, update


class OfflineQ:
    def run_offline(self, command: str, args: dict[str, Any]) -> dict[str, Any]:
        batch = parse(Batch, args)
        for t in batch.transitions:
            update(batch, t)
        return candidate(batch, len(batch.transitions), 0)


def service() -> OfflineQ:
    return OfflineQ()
