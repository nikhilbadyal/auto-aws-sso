"""Keep two runs (e.g. a scheduled one and a manual one) from driving the same Chrome profile at once."""

from __future__ import annotations

import contextlib
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows: no locking
    fcntl = None  # type: ignore[assignment]


@contextlib.contextmanager
def single_instance(path: Path, wait: float) -> Iterator[bool]:
    """Hold an exclusive lock on `path`, waiting up to `wait` seconds. Yields False if it could not be taken."""
    if fcntl is None:
        yield True
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as handle:
        deadline = time.monotonic() + wait
        announced = False
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    yield False
                    return
                if not announced:
                    print("Another auto-aws-sso run is in progress, waiting for it to finish.")
                    announced = True
                time.sleep(1)
        try:
            yield True
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
