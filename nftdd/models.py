"""Shared, serializable report vocabulary. Amounts and token IDs never cross JSON as floats."""

import csv
import io
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, getcontext

getcontext().prec = 110


def utc(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def short(a):
    return a[:6] + "…" + a[-4:] if a and len(a) > 15 else a or "Unknown"


def fmt(x):
    s = format(Decimal(str(x)), ",f")
    return s.rstrip("0").rstrip(".") if "." in s else s


@dataclass
class Move:
    tx: str
    block: int
    time: int
    index: int
    frm: str
    to: str
    quantity: str = "1"
    batch: int = 0
    block_hash: str = ""
    kind: str = "Transfer"
    sender: str = ""
    target: str = ""
    venue: str = ""
    order: str = ""
    amount: str = ""
    currency: str = ""
    basis: str = ""
    package: str = ""
    legs: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    signals: list = field(default_factory=list)
    context: list = field(default_factory=list)
    checked: bool = False
    role: str = ""
    related_payments: list = field(default_factory=list)

    @property
    def id(self):
        return f"{self.tx}:{self.index}:{self.batch}"

    @property
    def sale(self):
        return self.kind in (
            "Sale",
            "Auction",
            "Financed sale",
            "Package sale",
            "Paid mint",
        )

    @property
    def price(self):
        return (
            f"{fmt(self.amount)} {self.currency}"
            if self.amount
            else self.package or "—"
        )

    @property
    def usable(self):
        return (
            self.kind == "Sale"
            and bool(self.amount)
            and Decimal(self.amount) > 0
            and not self.signals
            and self.checked
            and self.quantity == "1"
            and self.currency
            in ("ETH", "WETH", "Blur Pool", "USDC", "USDT", "APE", "DAI")
        )

    @property
    def comparison(self):
        if not self.sale:
            return "Outside sale set"
        if self.package:
            return "Package only"
        if not self.amount:
            return "Price unresolved"
        if self.signals:
            return "Review activity"
        if self.usable:
            return "Candidate"
        if self.kind != "Sale" or self.quantity != "1":
            return "Different sale terms"
        return "Limited evidence"

    def row(self):
        return dict(
            asdict(self),
            id=self.id,
            date=utc(self.time),
            price=self.price,
            comparison=self.comparison,
        )


@dataclass
class Check:
    key: str
    title: str
    findings: list = field(default_factory=list)
    gaps: list = field(default_factory=list)
    scope: str = ""
    state: str = ""
    failures: list = field(default_factory=list)
    tests: list = field(default_factory=list)

    def test(self, name, observed, result="pass", ids=(), group=""):
        """One row of the check's decision table: what was tested, what the
        records show, and whether it counts against the NFT. Display only."""
        self.tests.append(
            dict(name=name, observed=str(observed), result=result, ids=list(ids), group=group)
        )

    def add(
        self, text, level="Context", evidence=(), certainty="Observed", next_step=""
    ):
        self.findings.append(
            dict(
                text=text,
                level=level,
                evidence=list(evidence),
                certainty=certainty,
                next_step=next_step,
            )
        )

    def gap(self, reason):
        if reason not in self.gaps:
            self.gaps.append(reason)

    @property
    def coverage(self):
        return self.state or (
            "Partial"
            if self.gaps and self.findings
            else "Unavailable"
            if self.gaps
            else "Checked"
            if self.findings
            else "Inapplicable"
        )

    @property
    def importance(self):
        return next(
            (
                l
                for l in ["Priority", "Review"]
                if any(f["level"] == l for f in self.findings)
            ),
            "Context",
        )

    @property
    def light(self):
        """red/yellow come from findings; gray means the check could not finish.
        A failed essential lookup can never read as green."""
        if any(f["level"] == "Priority" for f in self.findings):
            return "red"
        if any(f["level"] == "Review" for f in self.findings):
            return "yellow"
        if self.failures or self.state in ("Unsupported", "Inapplicable") or not self.findings:
            return "gray"
        return "green"

    @property
    def headline(self):
        return next(
            (f["text"] for f in self.findings if f["level"] == self.importance),
            next(iter(self.gaps), "No applicable observations."),
        )


@dataclass
class Report:
    contract: str
    token_id: int
    name: str = ""
    standard: str = "Unknown"
    owner: str = ""
    collection: str = ""
    floor: str = ""
    moves: list = field(default_factory=list)
    checks: list = field(default_factory=list)
    snapshot: dict = field(default_factory=dict)
    sources: list = field(default_factory=list)
    offer: dict = field(default_factory=dict)
    clusters: list = field(default_factory=list)
    image: str = ""
    investigation: dict = field(default_factory=dict)
    escalation: dict = field(default_factory=dict)

    def section(self, key):
        return next(c for c in self.checks if c.key == key)

    @property
    def overall(self):
        lights = [c.light for c in self.checks]
        for x in ("red", "yellow"):
            if x in lights:
                return x
        # "Nothing to test" (e.g. no sales) is not an incomplete report.
        if any(c.light == "gray" and c.state != "Inapplicable" for c in self.checks):
            return "gray"
        return "green"

    @property
    def sales(self):
        return [m for m in self.moves if m.sale]

    @property
    def gaps(self):
        return [f"{c.title} · {x}" for c in self.checks for x in c.gaps]

    def export(self):
        return dict(
            schema="provenance/2",
            chain=1,
            contract=self.contract,
            token_id=str(self.token_id),
            name=self.name,
            standard=self.standard,
            holder=self.owner,
            collection=self.collection,
            floor=self.floor,
            snapshot=self.snapshot,
            offer=self.offer,
            movements=[m.row() for m in self.moves],
            checks=[
                dict(
                    asdict(c),
                    coverage=c.coverage,
                    importance=c.importance,
                    light=c.light,
                )
                for c in self.checks
            ],
            sources=self.sources,
            overall=self.overall,
            clusters=self.clusters,
            image=self.image,
            investigation=self.investigation,
            escalation=self.escalation,
        )

    def csv(self):
        buf = io.StringIO()
        w = csv.writer(buf)
        fields = "date block tx index batch frm to quantity sender target kind venue order amount currency package basis comparison signals notes".split()
        w.writerow(["chain", "contract", "token_id"] + fields)
        for m in self.moves:
            row = m.row()
            vals = [
                str(row[k]) if not isinstance(row[k], list) else json.dumps(row[k])
                for k in fields
            ]
            w.writerow(
                ["1", self.contract, "'" + str(self.token_id)]
                + [
                    "'" + v if v.lstrip().startswith(("=", "+", "-", "@")) else v
                    for v in vals
                ]
            )
        return buf.getvalue()


def compare(old, new):
    if any(old.get(k) != new[k] for k in ("chain", "contract", "token_id", "schema")):
        raise ValueError(
            "Choose a report for this same chain, contract, token and schema."
        )
    # Earlier version 2 exports kept these references only in the context text.
    include_links = all("related_payments" in m for m in old["movements"])

    def rows(report):
        return {
            m["id"]: {
                k: v for k, v in m.items() if include_links or k != "related_payments"
            }
            for m in report["movements"]
        }

    a, b = rows(old), rows(new)
    out = {
        "Newly observed": sorted(b.keys() - a.keys()),
        "Absent in later scan": sorted(a.keys() - b.keys()),
        "Revised movement": sorted(k for k in a.keys() & b.keys() if a[k] != b[k]),
    }
    for key in ("holder", "floor", "offer", "standard", "name"):
        if old.get(key) != new.get(key):
            out[key] = [old.get(key), new.get(key)]
    out["Changed checks"] = [
        c["title"] for c in new["checks"] if c not in old["checks"]
    ]
    return out
