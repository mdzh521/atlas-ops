"""Connection-level reservations, serialized with cloud job submission."""

from collections import Counter
from typing import Literal

from pydantic import Field

from .catalog import PRODUCTS
from .common import Model, check

Category = Literal["network", "server", "k8s", "lb", "database"]


class Limits(Model):
    caps: dict[Category, int] = Field(default_factory=dict)
    rates: dict[Category, int] = Field(default_factory=dict)
    budget: int = Field(default=0, ge=0, le=10**12)
    currency: Literal["USD", "CNY", "MYR"] = "USD"

    def validate_values(self):
        check(all(0 <= v <= 1000000 for v in self.caps.values()), "数量上限须为 0 至 1000000")
        check(all(0 < v <= 10**10 for v in self.rates.values()), "月单价须大于零")


def policy(c, key):
    row = c.execute("SELECT config FROM limits_by_account WHERE id=?", (key,)).fetchone()
    return Limits.model_validate_json(row[0]) if row else Limits()


# Failed attempts can leave real resources behind. Share the reservation predicate
# between enforcement, individual account reports and cross-account cost totals.
_RESERVED = """(facts!='{}' OR EXISTS (SELECT 1 FROM jobs j WHERE j.asset=a.id AND j.live=1
    AND j.operation IN ('apply','import')))"""


def usage(c, key):
    return {
        r["id"]: PRODUCTS[r["product"]]["category"]
        for r in c.execute(
            "SELECT id,product FROM assets a WHERE (spec::json->>'connection')=? AND " + _RESERVED,
            (key,),
        )
    }


def portfolio(c):
    by_account = {}
    for r in c.execute(
        "SELECT (spec::json->>'connection') AS account,product FROM assets a WHERE " + _RESERVED
    ):
        if r["account"]:
            by_account.setdefault(r["account"], Counter())[PRODUCTS[r["product"]]["category"]] += 1
    rows = []
    for r in c.execute("""SELECT a.id,a.name,a.project,a.environment,a.cloud,l.config
    FROM connections a LEFT JOIN limits_by_account l ON l.id=a.id ORDER BY a.name"""):
        item = dict(r)
        raw = item.pop("config")
        limits = Limits.model_validate_json(raw) if raw else Limits()
        rows.append(dict(**item, **summary(limits, by_account.get(r["id"], Counter()))))
    return rows


def report(c, key):
    return summary(policy(c, key), Counter(usage(c, key).values()))


def summary(p, counts):
    return dict(
        **p.model_dump(),
        counts=counts,
        used=sum(p.rates.get(k, 0) * v for k, v in counts.items()),
        missing=sorted(counts.keys() - p.rates.keys()),
    )


def enforce(c, key, s, op):
    if not s.connection or op == "refresh":
        return
    p = policy(c, s.connection)
    if not p.caps and not p.budget:
        return
    records = usage(c, s.connection)
    if key in records:
        return
    category = s.scope()["category"]
    counts = Counter(records.values())
    counts[category] += 1
    if category in p.caps:
        check(counts[category] <= p.caps[category], "当前云账号的该类资源配额已用完", 409)
    if p.budget:
        check(not counts.keys() - p.rates.keys(), "请管理员补齐已占用类别和目标类别的月单价", 409)
        check(
            sum(p.rates[k] * v for k, v in counts.items()) <= p.budget, "超过该云账号的月度预算上限", 409
        )
