"""In-process frame source: frames set by code instead of the network.

Same pull interface as sources.alp.Receiver (current() -> Frame | None), so the Ambient effect runs
unchanged on it. Used by the step-response tool, the conformance vectors and tests; a generator
(e.g. a test pattern) can drive Ambient through it without UDP. Procedural effects (fire, stripes)
need no source at all: they are their own field.
"""
from .alp import Frame


class ProceduralSource:
    def __init__(self, src: str = "procedural", hz: float = 10):
        self.src, self.hz = src, hz
        self.frame: Frame | None = None
        self.seq = 0

    def send(self, rgb=None, edges: dict | None = None, fields: int = 4):
        """One frame: all l/r fields one colour (rgb), or explicit edges {"l": [...], "r": [...]}."""
        self.seq += 1
        if edges is None:
            edges = {"l": [tuple(rgb)] * fields, "r": [tuple(rgb)] * fields}
        self.frame = Frame(self.src, self.seq, self.hz, {k: [tuple(c) for c in v] for k, v in edges.items()})

    def stop(self):
        self.frame = None

    def current(self, now=None) -> Frame | None:
        return self.frame
