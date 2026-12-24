"""sampleprof: a low-overhead sampling CPU profiler for Python programs.

Quick use::

    import sampleprof

    with sampleprof.profile(rate=100) as session:
        do_work()
    session.result.save("profile.json")
"""

from .model import Frame, Profile, ProfileError, Stack
from .sampler import Sampler, profile

__version__ = "0.1.0"

__all__ = ["Frame", "Profile", "ProfileError", "Sampler", "Stack", "__version__", "profile"]
