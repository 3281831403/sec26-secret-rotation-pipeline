"""Secret rotation ledger pipeline

Stages talk to each other through plain dicts.  The shapes below are part of
the public contract and must stay stable:

    Record = {"id": int, "epoch": int, "secret": str, "generation": int, "phase": str, "body": str}
    Hit    = {"id": int, "epoch": int, "secret": str, "generation": int, "phase": str}
    Spec   = {"secret": str, "min_phase": str, "since": int, "limit": int}

阶段自轻到重为 staged、active、retiring、revoked；下界取该序列里的一个名字。 A condition limit stops at 50.

Work is accounted in abstract units.  Every stage charges a unit for each item
it touches.  When a caller supplies a meter the stage charges that one,
otherwise it charges a throw-away meter; that keeps the accounting free of
module level state and reproducible from run to run.
"""

__all__ = ["Meter", "__version__"]

__version__ = "rot-1"
VERSION = "rot-1"

PHASES = ('staged', 'active', 'retiring', 'revoked')
RANK = {name: position for position, name in enumerate(PHASES)}
PHASE_KEY = "phase"
ENTITY_KEY = "secret"
FLOOR_KEY = "min_phase"
LIMIT_MAX = 50
POSITIONAL = ('id', 'epoch', 'secret', 'generation', 'phase')


class Meter:
    """Accumulates abstract work units."""

    __slots__ = ("ops",)

    def __init__(self):
        self.ops = 0

    def charge(self, units=1):
        units = int(units)
        if units > 0:
            self.ops += units

    def reset(self):
        self.ops = 0

    def __repr__(self):  # pragma: no cover - debugging aid
        return "Meter(ops=%d)" % self.ops
