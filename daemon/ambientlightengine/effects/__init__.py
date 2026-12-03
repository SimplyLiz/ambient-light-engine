"""Effects: fields over space and time. Registry by id; the control plane selects effects by id."""
from .ambient import PROFILES, Ambient, Tuning
from .fire import Fire
from .stripes import PRIDE, Stripes

AMBIENT, FIRE = "ambient", "fire"


def registry(receiver, tuning: Tuning, stripes: dict | None = None) -> dict:
    """effect id -> factory. Coupled lamps started together share ONE effect object (one fire).
    stripes: extra static patterns {id: [[r, g, b], ...] bottom -> top} from config."""
    reg = {AMBIENT: lambda: Ambient(receiver, tuning), FIRE: Fire,
           "pride": lambda: Stripes(PRIDE)}
    for name, colors in (stripes or {}).items():
        reg[name] = (lambda c: (lambda: Stripes(c)))(colors)
    return reg


__all__ = ["PROFILES", "Ambient", "Tuning", "Fire", "Stripes", "PRIDE", "AMBIENT", "FIRE", "registry"]
