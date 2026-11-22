"""The health model (ADR-063): a logistic regression over a few transformed numbers of an account.

risk = sigmoid(bias + sum(weight * x)); rating = round(100 * (1 - risk)). The weights explain the rating: the
contribution of a factor is how many rating points the account would gain without it. Until enough real outcomes are
collected the weights are the expert ones below; stage 2 learns them from the labelled snapshots."""

import math
from collections.abc import Mapping
from dataclasses import dataclass, field

DAY_SCALE = 14.0  # days: how fast "young" and "a recent incident" fade


def transform(raw: Mapping[str, float]) -> dict[str, float]:
    """The raw numbers of a snapshot -> the model's inputs (counts on a log scale, ages as fading weights)."""
    days = max(float(raw.get("days_in_service", 0)), 0.0)
    since = float(raw.get("days_since_incident", -1))
    sent = float(raw.get("sent_7d", 0))
    failed = float(raw.get("failed_7d", 0))
    log = math.log1p
    return {
        "young": math.exp(-days / DAY_SCALE),
        "service_age": log(days),
        "recent_incident": math.exp(-since / DAY_SCALE) if since >= 0 else 0.0,
        "incidents_90d": log(float(raw.get("incidents_90d", 0))),
        "sends_1d": log(float(raw.get("sends_1d", 0))),
        "sends_7d": log(float(raw.get("sends_7d", 0))),
        "joins_1d": log(float(raw.get("joins_1d", 0))),
        "joins_7d": log(float(raw.get("joins_7d", 0))),
        "leaves_7d": log(float(raw.get("leaves_7d", 0))),
        "flood_waits_7d": log(float(raw.get("flood_waits_7d", 0))),
        "fail_rate_7d": failed / (sent + failed) if sent + failed >= 5 else 0.0,
        "dialogs_7d": log(float(raw.get("dialogs_7d", 0))),
        "activity_7d": log(float(raw.get("activity_7d", 0))),
        "premium": float(raw.get("premium", 0)),
        "profile": (float(raw.get("has_username", 0)) + float(raw.get("has_photo", 0)) + float(raw.get("has_bio", 0)))
        / 3,
        "country_mismatch": float(raw.get("country_mismatch", 0)),
        # Work compared with its own safe amount and with what blocked accounts did the day before (1 = as much):
        # only what is above 80 % / 50 % counts, capped so one wild day does not dwarf everything.
        "over_safe": min(3.0, max(0.0, float(raw.get("load_vs_safe", 0)) - 0.8)),
        "near_blocks": min(3.0, max(0.0, float(raw.get("load_vs_blocks", 0)) - 0.5)),
    }


@dataclass(frozen=True)
class Model:
    version: str
    bias: float
    weights: dict[str, float] = field(default_factory=dict)
    learned: bool = False  # false: the expert weights (cold start)

    def logit(self, x: Mapping[str, float]) -> float:
        return self.bias + sum(w * x.get(name, 0.0) for name, w in self.weights.items())

    def risk(self, x: Mapping[str, float]) -> float:
        return 1 / (1 + math.exp(-self.logit(x)))


def rating_of(risk: float) -> int:
    return max(0, min(100, round(100 * (1 - risk))))


# Base risk ~5 % a week. Signs from what is known about Telegram limits (ADR-050): load, joins, fresh incidents, errors
# and a young account raise the risk; age, warm-up, Premium and a full profile lower it.
EXPERT = Model(
    version="expert-1",
    bias=-3.0,
    weights={
        "young": 1.0,
        "service_age": -0.25,
        "recent_incident": 3.0,
        "incidents_90d": 0.8,
        "sends_1d": 0.35,
        "sends_7d": 0.15,
        "joins_1d": 0.5,
        "joins_7d": 0.2,
        "leaves_7d": 0.1,
        "flood_waits_7d": 0.6,
        "fail_rate_7d": 1.5,
        "dialogs_7d": -0.15,
        "activity_7d": -0.1,
        "premium": -0.4,
        "profile": -0.3,
        "country_mismatch": 0.4,
        "over_safe": 2.0,  # half over its safe amount: +1.4 to the log-odds
        "near_blocks": 3.5,  # as much as blocked accounts did the day before: +1.75 (out of the green)
    },
)


def reasons(model: Model, x: Mapping[str, float], top: int = 3) -> list[dict[str, object]]:
    """The factors that move the rating most: {factor, points} — points < 0 cost the account rating, > 0 help it.
    Points = the rating without the factor minus the rating with it, so they read as "this costs 12 points"."""
    base = rating_of(model.risk(x))
    impacts = []
    for name, weight in model.weights.items():
        value = x.get(name, 0.0)
        if not weight or not value:
            continue
        without = rating_of(model.risk({**x, name: 0.0}))
        points = base - without
        if points:
            impacts.append({"factor": name, "points": points})
    hurting = sorted((i for i in impacts if int(i["points"]) < 0), key=lambda i: int(i["points"]))[:top]
    helping = sorted((i for i in impacts if int(i["points"]) > 0), key=lambda i: -int(i["points"]))[:2]
    return [*hurting, *helping]
