"""Query only outcomes actually recorded in this rehearsal."""

from __future__ import annotations

from .model import COLUMN, PLANS, TRAFFIC, Data, holders, minimal_exits, require


def names(profile: str, jobs: tuple[str, ...]) -> dict[str, str]:
    result = {j: j for j in jobs}
    for actor, request in PLANS[profile].requests.items():
        action = "withdraw" if actor == "change" else "withdraw-follow"
        result[action] = "column" if request is COLUMN else "index"
    return result


def choose(result: Data, profile: str, keep: list[str], need: str = "both") -> Data:
    require(profile in result["profiles"], "This profile was not recorded.")
    require(need in (*TRAFFIC, "both"), "Unknown traffic requirement.")
    jobs = holders(result["batches"], result["reports"])
    labels = names(profile, jobs)
    require(
        set(keep) <= set(labels.values()),
        "Selectable actors here are " + ", ".join(labels.values()),
    )
    required = set(TRAFFIC) if need == "both" else {need}
    trials = result["profiles"][profile]["results"]
    admitted: list[Data] = [
        dict(r, restored=required <= set(r["completed"]))
        for r in trials
        if not any(labels[action] in keep for action in r["actions"])
    ]
    minimal = minimal_exits(admitted)
    options = [
        {
            "choice": r["choice"],
            "steps": [
                ("commit " if action in jobs else "withdraw ") + labels[action]
                for action in r["actions"]
            ],
            "completed": r["completed"],
        }
        for r in admitted
        if r["choice"] in minimal
    ]
    return {
        "run": result["run"],
        "profile": profile,
        "need": need,
        "keep": sorted(set(keep)),
        "tested": len(trials),
        "admitted": len(admitted),
        "options": options,
    }


def explain(answer: Data) -> str:
    lines = [
        f"{answer['profile']}   ·   {answer['admitted']} of {answer['tested']} measured trials allowed   ·   target {answer['need']}",
    ]
    if not answer["options"]:
        return lines[0] + "\nNo measured intervention meets those constraints."
    lines.append("Inclusion-minimal options in this rehearsal")
    for item in answer["options"]:
        steps = ", ".join(item["steps"]) or "no action"
        lines.append(f"  {steps}   ·   served {', '.join(item['completed'])}   [{item['choice']}]")
    return "\n".join(lines)
