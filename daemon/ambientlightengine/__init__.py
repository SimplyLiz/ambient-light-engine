"""AmbientLightEngine reference daemon.

    Sources (ALP, procedural) --frames--> Effects (ambient, fire, stripes) --sample(points)-->
    Engine (Device: smoothing, curve, floor, gain, brightness; Runtime: clock, ownership)
    --RGB8--> Drivers (Govee LAN, WLED) --> lamps
    Session (take, release, guard, resume) and Control (HTTP) drive it.

Spec: docs/spec/engine.md. Conformance vectors: conformance/.
"""
__version__ = "0.1.0"
