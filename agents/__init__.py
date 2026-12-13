"""Policies receive only the current seat's M1 projection."""
from dataclasses import dataclass, field
from random import Random
from typing import Protocol

from environments import PlayerView

from .catalog import SeasonCatalog
from .heuristic import HeuristicAgent, HeuristicConfig
from .heuristic_v2 import HeuristicV2

POLICY_KINDS = ("random", "heuristic", "heuristic-v2", "random-end-biased")


class Agent(Protocol):
    def reset(self, seed: int) -> None:
        """Begin an episode using this seat's policy RNG seed."""

    def act(self, view: PlayerView) -> int:
        """Return an index into this decision's visible legal menu."""


class RandomAgent:
    def __init__(self) -> None:
        self._rng = Random()

    def reset(self, seed: int) -> None:
        self._rng.seed(seed)

    def act(self, view: PlayerView) -> int:
        return self._rng.randrange(len(view.actions))


class EndBiasedRandomAgent(RandomAgent):
    """Diagnostic control. Give end 1/8 probability when the menu has at least eight labels."""

    def act(self, view: PlayerView) -> int:
        if len(view.actions) < 8 or '["end"]' not in view.actions:
            return super().act(view)
        end = view.actions.index('["end"]')
        if self._rng.randrange(8) == 0:
            return end
        index = self._rng.randrange(len(view.actions) - 1)
        return index + (index >= end)


@dataclass(frozen=True)
class PolicySpec:
    """Serializable specification for built-in policies."""

    name: str
    kind: str
    config: HeuristicConfig = field(default_factory=HeuristicConfig)

    def __post_init__(self) -> None:
        if not self.name.strip() or self.kind not in POLICY_KINDS:
            raise ValueError("expected a policy name and a supported policy kind")
        if self.kind.startswith("random") and self.config != HeuristicConfig():
            raise ValueError("random policy does not use heuristic configuration")

    def build(self, *, catalog: SeasonCatalog | None = None, mode: str = "") -> Agent:
        if self.kind == "random":
            return RandomAgent()
        if self.kind == "random-end-biased":
            return EndBiasedRandomAgent()
        if self.kind == "heuristic-v2":
            if catalog is None:
                raise ValueError("heuristic-v2 needs a static season catalog")
            return HeuristicV2(catalog, mode, self.config)
        return HeuristicAgent(self.config)
