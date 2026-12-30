"""Simple drill language for the MVP run loop.

Examples accepted:

    3 body + 1 head
    3 body, 1 head
    2 body 1 head
    3A + 1 head

Order is optional. When ordered=True, hits must land in the listed sequence;
otherwise any order is fine as long as counts are met.

Zone aliases map onto the built-in USPSA-style names used by targets.py:
body → A, head → A-head.
"""

from __future__ import annotations


# Default stage: IDPA 5x5 Classifier (25 rounds).
# Draw, hands, and reload cannot be detected — scored as shots on paper.
# A head still required with a hit in the body is a -5.
MOZAMBIQUE = {"name": "Mozambique", "text": "2 body + 1 head", "ordered": True, "note": "2 body then 1 head"}

IDPA_5X5 = (
    {"name": "String 1", "text": "5 body", "note": "both hands, body center"},
    {"name": "String 2", "text": "5 body", "note": "dominant hand only, body center"},
    {"name": "String 3", "text": "5 body, reload, 5 body", "note": "slide-lock reload"},
    {"name": "String 4", "text": "4 body + 1 head", "ordered": True, "note": "4 body then 1 head, order mandatory"},
)


import re
from dataclasses import dataclass, field

# User-facing tokens → TargetSpec zone names.
ZONE_ALIASES: dict[str, str] = {
    "body": "A",
    "a": "A",
    "azone": "A",
    "a-zone": "A",
    "head": "A-head",
    "a-head": "A-head",
    "ahead": "A-head",
    "headbox": "A-head",
    "head-box": "A-head",
}

IDPA_ALIASES: dict[str, str] = {
    "body": "-0",
    "a": "-0",
    "azone": "-0",
    "a-zone": "-0",
    "-0": "-0",
    "body-0": "body-0",
    "body-1": "body-1",
    "body-3": "outer-3",
    "outer-3": "outer-3",
    "head": "head",
    "a-head": "head",
    "ahead": "head",
    "headbox": "head",
    "head-box": "head-box",
    "head-0": "head-0",
    "target": "any",
    "any": "any",
    "ontarget": "any",
}

_TOKEN = re.compile(
    r"(\d+)\s*(body-0|body-1|body-3|outer-3|head-0|head-box|body|head|target|any|ontarget|a-zone|azone|a-head|ahead|headbox|a)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class DrillRequirement:
    """How many hits are required in a named scoring zone."""

    zone: str  # TargetSpec zone name, e.g. "A" or "A-head"
    count: int
    label: str  # original user-facing label, e.g. "body"


@dataclass
class SimpleDrill:
    """A compact drill definition."""

    requirements: tuple[DrillRequirement, ...]
    ordered: bool = False
    repeat: bool = False
    limited: bool = True
    delay_min_s: float = 3.0
    delay_max_s: float = 6.0
    label: str = ""

    def __post_init__(self) -> None:
        if not self.requirements:
            raise ValueError("drill needs at least one zone requirement")
        if self.delay_min_s < 0 or self.delay_max_s < self.delay_min_s:
            raise ValueError("delay window must satisfy 0 <= min <= max")
        for req in self.requirements:
            if req.count <= 0:
                raise ValueError(f"requirement count must be positive, got {req.count}")

    @property
    def total_hits(self) -> int:
        return sum(r.count for r in self.requirements)

    def describe(self) -> str:
        parts = [f"{r.count} {r.label}" for r in self.requirements]
        text = " + ".join(parts)
        if self.ordered:
            text += " (ordered)"
        if self.repeat:
            text += " (repeat)"
        return text

    def to_dict(self) -> dict:
        return {
            "requirements": [
                {"zone": r.zone, "count": r.count, "label": r.label}
                for r in self.requirements
            ],
            "ordered": self.ordered,
            "repeat": self.repeat,
            "delay_min_s": self.delay_min_s,
            "delay_max_s": self.delay_max_s,
            "label": self.label,
        }

    @classmethod
    def from_dict(cls, data: object) -> "SimpleDrill":
        if not isinstance(data, dict):
            raise ValueError("drill must be a JSON object")
        raw = data.get("requirements")
        if not isinstance(raw, list) or not raw:
            raise ValueError("drill requirements must be a non-empty list")
        reqs = []
        for item in raw:
            if not isinstance(item, dict):
                raise ValueError("each requirement must be an object")
            reqs.append(
                DrillRequirement(
                    zone=str(item["zone"]),
                    count=int(item["count"]),
                    label=str(item.get("label", item["zone"])),
                )
            )
        return cls(
            requirements=tuple(reqs),
            ordered=bool(data.get("ordered", False)),
            repeat=bool(data.get("repeat", False)),
            delay_min_s=float(data.get("delay_min_s", 5.0)),
            delay_max_s=float(data.get("delay_max_s", 10.0)),
            label=str(data.get("label", "")),
        )


def parse_drill(
    text: str,
    *,
    ordered: bool = False,
    repeat: bool = False,
    delay_min_s: float = 3.0,
    delay_max_s: float = 6.0,
    target_key: str = "uspsa",
) -> SimpleDrill:
    """Parse a short drill string into a SimpleDrill."""
    if type(text) is not str or not text.strip():
        raise ValueError("drill text is required, e.g. '3 body + 1 head'")
    # Reload cannot be detected. Treat it as a separator and sum the shots.
    text = re.sub(r"\breloads?\b", " ", text, flags=re.IGNORECASE)
    matches = list(_TOKEN.finditer(text))
    if not matches:
        raise ValueError(
            f"could not parse drill {text!r}; try e.g. '3 body + 1 head'"
        )
    # Reject leftover alphabetic tokens that look like zone words we missed.
    residual = _TOKEN.sub(" ", text)
    residual = re.sub(r"[+,/&]|and\b", " ", residual, flags=re.IGNORECASE)
    leftover = residual.strip()
    if re.search(r"[A-Za-z]", leftover):
        raise ValueError(
            f"unrecognized tokens in drill {text!r}: {leftover!r}"
        )

    requirements: list[DrillRequirement] = []
    for match in matches:
        count = int(match.group(1))
        label = match.group(2).lower()
        aliases = IDPA_ALIASES if target_key == "idpa" else ZONE_ALIASES
        zone = aliases.get(label)
        if zone is None:
            raise ValueError(f"unknown zone label {label!r}")
        requirements.append(DrillRequirement(zone=zone, count=count, label=label))

    return SimpleDrill(
        requirements=tuple(requirements),
        ordered=ordered,
        repeat=repeat,
        delay_min_s=delay_min_s,
        delay_max_s=delay_max_s,
        label=text.strip(),
    )


@dataclass
class DrillProgress:
    """Live progress against a SimpleDrill."""

    drill: SimpleDrill
    hits: list[str] = field(default_factory=list)  # zone names in arrival order

    def remaining(self) -> dict[str, int]:
        need: dict[str, int] = {}
        for r in self.drill.requirements:
            need[r.zone] = need.get(r.zone, 0) + r.count
        for zone in self.hits:
            if zone in need and need[zone] > 0:
                need[zone] -= 1
        return {z: n for z, n in need.items() if n > 0}

    @property
    def complete(self) -> bool:
        return not self.remaining()

    def accept(self, zone: str) -> tuple[bool, str]:
        """Record a hit. Returns (accepted, reason)."""
        if self.complete:
            return False, "drill already complete"
        # Limited: a fixed number of rounds. Misses spend a round.
        if self.drill.limited:
            fired = getattr(self, "_fired", 0)
            if fired >= self.drill.total_hits:
                return False, "limited: no rounds left"
            self._fired = fired + 1

        if self.drill.ordered:
            # Next required zone in sequence. A miss still spends the slot.
            sequence: list[str] = []
            for req in self.drill.requirements:
                sequence.extend([req.zone] * req.count)
            slot = len(self.hits)
            if slot >= len(sequence):
                return False, "sequence complete"
            expected = sequence[slot]
            # General zones accept their specific variants.
            ok = zone == expected or zone == "-5"
            if not ok:
                if expected in ("head", "head-0") and zone.startswith("head"):
                    ok = True
                elif expected in ("-0", "body", "body-0") and zone.startswith("body"):
                    ok = True
            self.hits.append(expected if ok else zone)
            if not ok:
                return False, f"expected {expected}, got {zone}"
            return True, "ok"

        remaining = self.remaining()
        # IDPA: body is -0/-1/-3 (stored as "-0"); head box is the circle
        # ("head", 0) or the rest of the square ("head-1", -1).
        match = zone
        # Head still required and the hit landed in the body: full -5, not a body hit.
        # head-1 is the rest of the head box; it satisfies a head requirement.
        if zone in ("-0", "-1", "-3") and "head" in remaining and "-0" not in remaining:
            return False, "miss (-5): head required, hit body"
        if zone in ("-0", "-1", "-3") and "-0" in remaining:
            match = "-0"
        elif zone in ("head", "head-1") and "head" in remaining:
            match = "head"
        elif zone != "-5" and "any" in remaining:
            match = "any"
        if match not in remaining:
            # Unlimited: extra hits in a required zone are kept and can replace worse scores.
            if not self.drill.limited and match in {r.zone for r in self.drill.requirements}:
                self.hits.append(match)
                return True, "extra (unlimited)"
            return False, f"{zone} not required (still need {remaining})"
        self.hits.append(match)
        return True, "ok"

    def status_line(self) -> str:
        if self.complete:
            return f"complete ({len(self.hits)}/{self.drill.total_hits})"
        parts = [f"{n} {z}" for z, n in self.remaining().items()]
        return f"need {', '.join(parts)} ({len(self.hits)}/{self.drill.total_hits})"
