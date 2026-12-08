"""Triage agent package.

The public names are loaded lazily (PEP 562 module ``__getattr__``):
importing a helper such as ``agent.security`` must not build the whole
triage graph. Otherwise the repair package (which uses ``agent.security``)
and the triage graph (which uses the repair package) import each other in
a circle, and any entry point that imports the repair side first crashes.
"""

from importlib import import_module

__all__ = ["TriageState", "build_graph", "graph"]

_LAZY = {
    "graph": "ci_triage_agent.agent.graph",
    "build_graph": "ci_triage_agent.agent.graph",
    "TriageState": "ci_triage_agent.agent.state",
}


def __getattr__(name: str):
    if name in _LAZY:
        return getattr(import_module(_LAZY[name]), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
