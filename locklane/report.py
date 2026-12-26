"""Build a portable report with no CDN dependencies, uploads or RPCs."""

from __future__ import annotations

import json
from importlib.resources import files
from pathlib import Path

from .audit import read_trace, verify
from .model import Data, holders
from .options import names


def view_data(rows: list[Data]) -> Data:
    result = verify(rows)
    jobs = holders(result["batches"], result["reports"])
    actions = {k: names(k, jobs) for k in result["profiles"]}
    return {"summary": result, "jobs": jobs, "actions": actions, "rows": rows}


def encode(value: object) -> str:
    """A JSON data block must not be able to terminate its script element."""
    data = json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    return data.replace("&", r"\u0026").replace("<", r"\u003c").replace(">", r"\u003e")


def render(rows: list[Data]) -> str:
    payload = view_data(rows)
    directory = files("locklane").joinpath("view")

    def read(path: str) -> str:
        return directory.joinpath(path).read_text(encoding="utf-8")

    return (
        read("index.html")
        .replace("/* STYLE */", read("style.css"))
        .replace("/* PLOT */", read("plot.js"))
        .replace("/* VIEW */", read("viewer.js"))
        .replace("/* DATA */", encode(payload))
    )


def export(trace: Path, destination: Path) -> None:
    result = render(read_trace(trace))
    destination.parent.mkdir(exist_ok=True, parents=True)
    with destination.open("x", encoding="utf-8", newline="\n") as f:
        f.write(result)
