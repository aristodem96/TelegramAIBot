"""Learning the health model from the labelled snapshots (ADR-063, stage 2).

A logistic regression with an L2 penalty, fitted by Newton's method in plain Python (the model has ~16 inputs: no
library is needed). The snapshots are split by time: the model learns on the older 80 % of days and is checked on the
newest 20 % it never saw (how it would have done in real life). It becomes the active model only if it predicts those
days better than the model in use; then it is refitted on all the days. Every attempt is kept, with its numbers."""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AccountHealthDay, HealthModel
from app.services.health.model import EXPERT, Model, transform

MIN_SAMPLES = 200  # labelled snapshots before the first training
MIN_POSITIVES = 30  # ... with an incident among them (ADR-063)
MIN_TEST_POSITIVES = 5  # incidents in the newest days, or the check says nothing
TEST_SHARE = 0.2
L2 = 1.0
AUC_MARGIN = 0.005  # a new model must rank better by this, or as well with a smaller Brier error

FEATURES = tuple(EXPERT.weights)
TRAIN_WEEKDAY = 0  # Monday: the worker's weekly training (cron in tg_worker)
TRAIN_AT = time(4, 10)  # UTC, before the 06:40 snapshot


def next_training(now: datetime) -> datetime:
    """When the worker tries to train next (every Monday at `TRAIN_AT` UTC)."""
    now = now.astimezone(UTC)
    day = now.date() + timedelta(days=(TRAIN_WEEKDAY - now.weekday()) % 7)
    at = datetime.combine(day, TRAIN_AT, UTC)
    return at if at > now else at + timedelta(days=7)


@dataclass(frozen=True)
class Fitted:
    bias: float
    weights: dict[str, float]


def _sigmoid(z: float) -> float:
    if z >= 0:
        return 1 / (1 + math.exp(-z))
    e = math.exp(z)
    return e / (1 + e)


def _solve(a: list[list[float]], b: list[float]) -> list[float]:
    """a x = b by Gaussian elimination with partial pivoting (a is small and, with the penalty, well conditioned)."""
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(m[r][col]))
        m[col], m[pivot] = m[pivot], m[col]
        if abs(m[col][col]) < 1e-12:
            continue
        for r in range(n):
            if r != col:
                f = m[r][col] / m[col][col]
                if f:
                    m[r] = [x - f * y for x, y in zip(m[r], m[col], strict=True)]
    return [m[i][n] / m[i][i] if abs(m[i][i]) > 1e-12 else 0.0 for i in range(n)]


def fit_logistic(rows: Sequence[dict[str, float]], labels: Sequence[bool], l2: float = L2, iters: int = 30) -> Fitted:
    """Weights for `FEATURES`: the inputs are standardised, fitted, and the weights turned back to the raw inputs, so
    the result is a plain `Model` (risk = sigmoid(bias + sum w x)). The bias is not penalised."""
    names = FEATURES
    n = len(rows)
    means = {f: sum(r.get(f, 0.0) for r in rows) / n for f in names}
    stds = {f: math.sqrt(sum((r.get(f, 0.0) - means[f]) ** 2 for r in rows) / n) or 1.0 for f in names}
    x = [[1.0, *((r.get(f, 0.0) - means[f]) / stds[f] for f in names)] for r in rows]
    y = [1.0 if label else 0.0 for label in labels]
    k = len(names) + 1
    beta = [0.0] * k
    base = sum(y) / n
    beta[0] = math.log(max(base, 1e-6) / max(1 - base, 1e-6))
    for _ in range(iters):
        p = [_sigmoid(sum(b * v for b, v in zip(beta, xi, strict=True))) for xi in x]
        grad = [sum((p[i] - y[i]) * x[i][j] for i in range(n)) + (l2 * beta[j] if j else 0.0) for j in range(k)]
        hess = [[0.0] * k for _ in range(k)]
        for i in range(n):
            w = p[i] * (1 - p[i])
            if not w:
                continue
            xi = x[i]
            for a in range(k):
                wa = w * xi[a]
                if wa:
                    row = hess[a]
                    for c in range(k):
                        row[c] += wa * xi[c]
        for j in range(1, k):
            hess[j][j] += l2
        step = _solve(hess, grad)
        beta = [b - s for b, s in zip(beta, step, strict=True)]
        if max(abs(s) for s in step) < 1e-6:
            break
    weights = {f: beta[j + 1] / stds[f] for j, f in enumerate(names)}
    bias = beta[0] - sum(beta[j + 1] * means[f] / stds[f] for j, f in enumerate(names))
    return Fitted(bias, weights)


def _risk(fitted: Fitted, x: dict[str, float]) -> float:
    return _sigmoid(fitted.bias + sum(fitted.weights[f] * x.get(f, 0.0) for f in FEATURES))


def auc(scores: Sequence[float], labels: Sequence[bool]) -> float | None:
    """The chance that a random day with an incident got a higher risk than a random day without (ties count half)."""
    pos = [s for s, label in zip(scores, labels, strict=True) if label]
    neg = [s for s, label in zip(scores, labels, strict=True) if not label]
    if not pos or not neg:
        return None
    ranked = sorted((s, i) for i, s in enumerate(scores))
    ranks = [0.0] * len(scores)
    i = 0
    while i < len(ranked):
        j = i
        while j + 1 < len(ranked) and ranked[j + 1][0] == ranked[i][0]:
            j += 1
        for t in range(i, j + 1):
            ranks[ranked[t][1]] = (i + j) / 2 + 1
        i = j + 1
    pos_ranks = sum(r for r, label in zip(ranks, labels, strict=True) if label)
    return (pos_ranks - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg))


def brier(scores: Sequence[float], labels: Sequence[bool]) -> float:
    return sum((s - (1.0 if label else 0.0)) ** 2 for s, label in zip(scores, labels, strict=True)) / len(scores)


def as_model(row: HealthModel) -> Model:
    return Model(version=row.version, bias=row.bias, weights=dict(row.weights), learned=True)


async def active_model(db: AsyncSession) -> Model:
    """The model in use: the active learned version, or the expert weights until there is one."""
    row = await db.scalar(select(HealthModel).where(HealthModel.active.is_(True)).limit(1))
    return as_model(row) if row is not None else EXPERT


async def train(db: AsyncSession, now: datetime | None = None, *, force: bool = False) -> HealthModel | None:
    """One training attempt. None when there is too little data (`force` skips the minimums, not the check against the
    model in use). The attempt is recorded; it is made active only if it predicted the newest days better. Caller
    commits."""
    now = now or datetime.now(UTC)
    rows = list(
        await db.execute(
            select(AccountHealthDay.day, AccountHealthDay.features, AccountHealthDay.label)
            .where(AccountHealthDay.label.is_not(None))
            .order_by(AccountHealthDay.day, AccountHealthDay.id)
        )
    )
    positives = sum(1 for r in rows if r.label)
    if not force and (len(rows) < MIN_SAMPLES or positives < MIN_POSITIVES):
        return None
    if len(rows) < 10 or not positives or positives == len(rows):
        return None
    days = sorted({r.day for r in rows})
    cut_day = days[max(1, int(len(days) * (1 - TEST_SHARE)))] if len(days) > 1 else days[-1]
    train_rows = [r for r in rows if r.day < cut_day] or rows
    test_rows = [r for r in rows if r.day >= cut_day]
    x_train = [transform(r.features) for r in train_rows]
    y_train = [bool(r.label) for r in train_rows]
    x_test = [transform(r.features) for r in test_rows]
    y_test = [bool(r.label) for r in test_rows]
    current = await active_model(db)
    count = await db.scalar(select(func.count()).select_from(HealthModel)) or 0
    version = f"learned-{count + 1}"
    candidate = fit_logistic(x_train, y_train) if 0 < sum(y_train) < len(y_train) else None
    test_pos = sum(y_test)
    new_scores = [_risk(candidate, x) for x in x_test] if candidate else []
    cur_scores = [current.risk(x) for x in x_test]
    new_auc, cur_auc = (auc(new_scores, y_test) if candidate else None), auc(cur_scores, y_test)
    new_brier = brier(new_scores, y_test) if candidate and x_test else None
    cur_brier = brier(cur_scores, y_test) if x_test else None
    if candidate is None:
        note, better = "NOTHING_TO_LEARN", False  # the older days have no incident (or only incidents)
    elif test_pos < MIN_TEST_POSITIVES or new_auc is None or cur_auc is None:
        note, better = "FEW_TEST_INCIDENTS", False  # too few incidents in the newest days to check it
    else:
        assert new_brier is not None and cur_brier is not None
        better = new_auc > cur_auc + AUC_MARGIN or (abs(new_auc - cur_auc) <= AUC_MARGIN and new_brier < cur_brier)
        note = "ACTIVE" if better else "NOT_BETTER"
    final = fit_logistic([*x_train, *x_test], [*y_train, *y_test]) if better else candidate
    record = HealthModel(
        version=version,
        bias=final.bias if final else current.bias,
        weights=final.weights if final else dict(current.weights),
        active=better,
        trained_at=now,
        samples=len(rows),
        positives=positives,
        test_samples=len(test_rows),
        test_positives=test_pos,
        auc=new_auc,
        brier=new_brier,
        compared_version=current.version,
        compared_auc=cur_auc,
        compared_brier=cur_brier,
        note=note,
    )
    if better:
        await db.execute(update(HealthModel).where(HealthModel.active.is_(True)).values(active=False))
    db.add(record)
    await db.flush()
    return record
