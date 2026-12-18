import json
import math
import os
import re
import tempfile
import time
from pathlib import Path


SERIAL_PATTERN = re.compile(r"[A-Za-z0-9_.~-]+")


def valid_serial(serial):
    return (
        isinstance(serial, str)
        and serial not in (".", "..")
        and SERIAL_PATTERN.fullmatch(serial) is not None
    )


def write_state(path, state):
    path = Path(path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as file:
            temporary = Path(file.name)
            json.dump(state, file)
            file.flush()
        os.replace(temporary, path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def read_state(path, max_age):
    with Path(path).open(encoding="utf-8") as file:
        state = json.load(file)
    if not isinstance(state, dict) or state.get("version") != 1:
        raise ValueError("Unsupported discovery state")
    instance = state.get("instance")
    sequence = state.get("sequence")
    observed_at = state.get("observed_at")
    ok = state.get("ok")
    serials = state.get("serials")
    error = state.get("error")
    if (
        not isinstance(instance, str) or not instance
        or type(sequence) is not int or sequence < 1
        or type(observed_at) not in (int, float) or not math.isfinite(observed_at)
        or type(ok) is not bool
        or not isinstance(serials, list)
        or any(not valid_serial(serial) for serial in serials)
        or len(serials) != len(set(serials))
        or not isinstance(error, str)
        or (ok and error)
        or (not ok and (not error or serials))
    ):
        raise ValueError("Invalid discovery state")
    age = time.time() - observed_at
    if age < -5 or age > max_age:
        raise ValueError("Discovery state is stale or has an invalid timestamp")
    return state
