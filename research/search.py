"""Enumerate independent preference dimensions for paired-seed evaluation."""
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import islice, product

from agents import HeuristicConfig, PolicySpec
from agents.heuristic import Economy


@dataclass(frozen=True)
class SearchSpace:
    lineups: tuple[tuple[str, ...], ...] = ((),)
    bands: tuple[tuple[str, ...], ...] = ((),)
    equipment: tuple[tuple[str, ...], ...] = ((),)
    economies: tuple[Economy, ...] = (Economy(),)

    def candidates(self, *, limit: int | None = None) -> Iterator[PolicySpec]:
        """Build reusable policy specs. Priorities only influence legal visible choices."""
        if limit is not None and (type(limit) is not int or limit < 1):
            raise ValueError("candidate limit must be positive")
        axes = (self.lineups, self.bands, self.equipment, self.economies)
        if any(not axis or len(set(axis)) != len(axis) for axis in axes):
            raise ValueError("search dimensions must be nonempty and unique")
        combinations = product(*axes)
        for n, args in enumerate(islice(combinations, limit), 1):
            yield PolicySpec(f"search-{n:03d}", "heuristic", HeuristicConfig(*args))

    @classmethod
    def from_json(cls, config: dict) -> "SearchSpace":
        allowed = {"lineups", "bands", "equipment", "economies"}
        if not isinstance(config, dict) or config.keys() - allowed:
            raise ValueError("unexpected search configuration keys")
        parsed = {}
        for key, values in config.items():
            if not isinstance(values, list):
                raise ValueError(f"{key} must be an array")
            if key == "economies":
                if not all(isinstance(value, dict) for value in values):
                    raise ValueError("economies must contain objects")
                parsed[key] = tuple(Economy(**value) for value in values)
            else:
                if not all(isinstance(value, list) for value in values):
                    raise ValueError(f"{key} must contain arrays of IDs")
                parsed[key] = tuple(tuple(value) for value in values)
        return cls(**parsed)
