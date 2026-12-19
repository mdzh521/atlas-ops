"""Import monthly billing CSV snapshots. Never retain uploaded source rows."""

import csv
import hashlib
import io
import json
import re
import time
from datetime import date
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends
from pydantic import Field

from .common import Model, audit, check, db
from .connections import admin, lookup

router = APIRouter()


class Import(Model):
    connection: str
    month: str = Field(pattern=r"^20[0-9]{2}-(0[1-9]|1[0-2])$")
    currency: str = Field(pattern="^[A-Z]{3}$")
    source: str = Field(min_length=1, max_length=10000000)
    service: str = Field(min_length=1, max_length=150)
    amount: str = Field(min_length=1, max_length=150)
    unit: str = Field(min_length=1, max_length=150)
    period: str = Field(min_length=1, max_length=150)
    account: str = Field(default="", max_length=150)
    previous: str = ""
    confirm: str = ""


def parse(b, account):
    fields = [b.service, b.amount, b.unit, b.period] + ([b.account] if b.account else [])
    check(len(fields) == len(set(fields)), "各字段需选择不同列")
    reader = csv.reader(io.StringIO(b.source.lstrip("\ufeff"), newline=""), strict=True)
    totals = {}
    count = 0
    try:
        header = next(reader, [])
        check(len(header) == len(set(header)) and set(fields) <= set(header), "列名缺失或重复")
        for row in reader:
            if not row:
                continue
            n = reader.line_num
            check(len(row) == len(header), f"第 {n} 行列数不符")
            r = dict(zip(header, (v.strip() for v in row)))
            check(r[b.unit] == b.currency, f"第 {n} 行币种不符，请按币种拆分")
            check(
                re.fullmatch(re.escape(b.month) + r"(?:-\d\d(?:[ T].*)?)?", r[b.period])
                or r[b.period] == b.month.replace("-", ""),
                f"第 {n} 行账期不符",
            )
            if len(r[b.period]) >= 10:
                try:
                    date.fromisoformat(r[b.period][:10])
                except ValueError:
                    check(False, f"第 {n} 行日期无效")
            if b.account:
                check(account and r[b.account] == account, f"第 {n} 行账号与云连接不符")
            name = r[b.service]
            check(
                0 < len(name) <= 160 and re.fullmatch(r"[+-]?[0-9]{1,14}(?:\.[0-9]{1,9})?", r[b.amount]),
                f"第 {n} 行产品或金额无效，金额使用十进制数字",
            )
            totals[name] = totals.get(name, Decimal(0)) + Decimal(r[b.amount])
            count += 1
            check(count <= 100000 and len(totals) <= 2000, "每次最多 10 万条明细和 2000 个产品")
    except (csv.Error, InvalidOperation):
        check(False, "CSV 格式或金额错误")
    check(count, "没有可用账单明细")
    return dict(
        count=count,
        total=str(sum(totals.values())),
        services={k: str(v) for k, v in sorted(totals.items())},
        matched=bool(b.account),
    )


@router.post("/billing")
def upload(b: Import, u=Depends(admin)):
    with db("cloud") as c:
        account = lookup(c, b.connection)["account"]
    data = parse(b, account)
    key = (b.connection, b.month, b.currency)
    digest = hashlib.sha256(json.dumps([key, account, data], sort_keys=True).encode()).hexdigest()
    with db("cloud") as c:
        c.lock()
        check(lookup(c, b.connection)["account"] == account, "账号已更新", 409)
        old = c.execute(
            "SELECT digest FROM bills WHERE connection=? AND month=? AND currency=?", key
        ).fetchone()
        previous = old[0] if old else ""
        if not b.confirm:
            return dict(**data, digest=digest, previous=previous)
        check(
            b.confirm == digest and b.previous == previous, "预览内容或当前账单已变更，请重新预览", 409
        )
        check(previous != digest, "该账单已导入", 409)
        c.execute(
            "INSERT INTO bills VALUES(?,?,?,?,?,?,?) ON CONFLICT (connection,month,currency) DO UPDATE SET digest=excluded.digest,data=excluded.data,actor=excluded.actor,updated=excluded.updated",
            (*key, digest, json.dumps(data), u["name"], time.time()),
        )
    audit(
        u["name"],
        "billing.import",
        dict(
            connection=b.connection,
            month=b.month,
            currency=b.currency,
            digest=digest,
            previous=previous,
            count=data["count"],
        ),
    )
    return dict(digest=digest)


@router.get("/billing")
def listing(u=Depends(admin)):
    with db("cloud") as c:
        return [
            dict(
                connection=r["connection"],
                name=r["name"] or r["connection"],
                month=r["month"],
                currency=r["currency"],
                actor=r["actor"],
                updated=r["updated"],
                **json.loads(r["data"]),
            )
            for r in c.execute(
                """SELECT b.*,a.name FROM bills b LEFT JOIN connections a ON b.connection=a.id ORDER BY month DESC,a.name"""
            )
        ]
