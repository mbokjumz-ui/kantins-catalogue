"""Run Linux desktop tools with the user's library search path."""
import os
import sys


def system_environment():
    if not getattr(sys, "frozen", False):
        return None

    environment = os.environ.copy()
    original = environment.pop("LD_LIBRARY_PATH_ORIG", None)
    if original is None:
        environment.pop("LD_LIBRARY_PATH", None)
    else:
        environment["LD_LIBRARY_PATH"] = original
    return environment
