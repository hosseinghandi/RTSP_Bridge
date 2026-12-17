import json
from pathlib import Path


class BridgeError(RuntimeError):
    pass


with (Path(__file__).resolve().parent / "messages.json").open(encoding="utf-8") as file:
    MESSAGES = json.load(file)


def message(section, name, /, **values):
    return MESSAGES[section][name].format(**values)
