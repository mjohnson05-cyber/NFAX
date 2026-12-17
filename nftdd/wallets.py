"""Historical observations. Receiving an asset never establishes intent."""

from collections import defaultdict
from decimal import Decimal

from .data import DataError
from .events import COINS, WETH, ZERO, amount
from .models import fmt, short


def account(run, a, action, start=0, end=99999999, offset=1000, sort="asc", token=None):
    args = dict(
        module="account",
        action=action,
        address=a,
        startblock=start,
        endblock=end,
        sort=sort,
        offset=offset,
    )
    if token:
        args["contractaddress"] = token
    prev = None
    for page in range(1, 11):
        rows = run.es(**args, page=page, mutable=run.head is None or end >= run.head)
        if not isinstance(rows, list) or rows and rows[0] == prev:
            raise DataError("Invalid or repeated activity page")
        if rows:
            prev = rows[0]
        yield from (
            x
            for x in rows
            if x.get("isError", "0") == "0" and x.get("txreceipt_status") != "0"
        )
        if len(rows) < offset or offset < 1000:
            return
    raise DataError("Activity window truncated")


def profile(run, a):
    rows = []
    for action in ("txlist", "txlistinternal"):
        rows.extend(account(run, a, action, offset=50))
    dates = [int(x["timeStamp"]) for x in rows]
    incoming = sorted(
        [
            x
            for x in rows
            if x.get("to", "").lower() == a and int(x.get("value") or 0) > 0
        ],
        key=lambda x: int(x["timeStamp"]),
    )
    material = next((x for x in incoming if int(x["value"]) >= 10**16), None)
    return dict(first=min(dates, default=None), incoming=incoming, material=material)


def evidence(run, a, b, lo, hi):
    rows = []
    for action in ("txlist", "txlistinternal", "tokentx", "tokennfttx"):
        token = WETH if action == "tokentx" and run.archive else None
        for t in account(run, a, action, lo, hi, token=token):
            f = t.get("from", "").lower()
            d = t.get("to", "").lower()
            if f == d or not f or not d:
                continue
            asset = (
                t.get("contractAddress", "").lower() if action == "tokentx" else ZERO
            )
            nft = action == "tokennfttx"
            if not nft and (asset not in COINS or not int(t.get("value") or 0)):
                continue
            rows.append(
                (
                    int(t["timeStamp"]),
                    f,
                    d,
                    asset,
                    int(t.get("value") or 0),
                    t.get("hash", "").lower(),
                    nft,
                )
            )
    return rows


def inspect_pair(m, rows, all_txs):
    left, right = m.time - 30 * 86400, m.time + 30 * 86400
    subset = [
        r for r in rows if {r[1], r[2]} == {m.frm, m.to} and left <= r[0] <= right
    ]
    trades = {r[5] for r in subset if r[6] and r[5]}
    if len(trades) >= 3:
        m.context.append(
            f"{len(trades)} NFT transfer transactions between this pair within 30 days either side. Sales not assumed."
        )
    overlaps = set()
    for t, f, d, c, n, h, nft in subset:
        if nft or not h or h == m.tx or t == m.time:
            continue
        if h in trades or h in all_txs:
            if t > m.time and f == m.frm:
                overlaps.add(h)
            continue
        v, s = amount(n, c)
        if t > m.time and f != m.frm:
            continue
        label = "Earlier" if t < m.time else f"Later (+{(t - m.time) / 86400:.1f} days)"
        m.context.append(f"{label} {fmt(v)} {s} · {short(f)} → {short(d)} · {h}")
        if (
            f == m.frm
            and m.amount
            and (s == m.currency or {s, m.currency} <= set(["ETH", "WETH"]))
            and Decimal(v) >= Decimal(m.amount) * Decimal(".25")
        ):
            tag = (
                "Earlier funding candidate"
                if t < m.time
                else "Later reverse payment needs explanation"
            )
            m.related_payments.append(
                dict(frm=f, to=d, price=f"{fmt(v)} {s}", time=t, tx=h, reason=tag)
            )
            if tag not in m.signals:
                m.signals.append(tag)
    if overlaps:
        m.context.append(
            f"{len(overlaps)} later payments overlap NFT activity. Excluded as independent refunds."
        )


def two_hop(m, left, right):
    """Only surface same-asset paths close in amount and time, never merge identities."""
    bridges = defaultdict(list)
    for t, f, d, c, n, h, nft in left:
        if (
            not nft
            and f == m.frm
            and d not in (m.to, ZERO)
            and h != m.tx
            and abs(t - m.time) <= 30 * 86400
        ):
            bridges[d, c].append((t, n, h))
    for t, f, d, c, n, h, nft in right:
        if nft or d != m.to or h == m.tx:
            continue
        for t0, n0, h0 in bridges.get((f, c), [])[:20]:
            if h != h0 and 0 < t - t0 <= 86400 and n0 >= n >= n0 * 99 // 100 and n > 0:
                m.context.append(
                    f"Possible indirect flow via {short(f)}. Pooled funds may be unrelated. {h0} / {h}"
                )
                return


def deepen(run, r, check):
    sales = [m for m in r.sales if m.frm != ZERO and m.frm != m.to and m.kind == "Sale"]
    groups = defaultdict(list)
    for m in sales:
        groups[tuple(sorted((m.frm, m.to)))].append(m)
    priority = sorted(
        groups,
        key=lambda k: (
            bool(any(m.signals for m in groups[k])),
            len(groups[k]),
            groups[k][-1].time,
        ),
        reverse=True,
    )
    selected = (
        priority
        if run.deep or run.offline
        else list(
            dict.fromkeys(
                priority[:4]
                + priority[-1:]
                + [tuple(sorted((m.frm, m.to))) for m in sales[-2:]]
            )
        )
    )
    profiles = {}
    for k in selected:
        ms = groups[k]
        a, b = ms[0].to, ms[0].frm
        # Legacy replay files used 7,200 blocks/day. Live reads overfetch, then filter by timestamp.
        pad = (7200 if run.archive else 9000) * 30
        lo, hi = max(0, ms[0].block - pad), ms[-1].block + pad
        rows = run.attempt(check, "Pair history", lambda: evidence(run, a, b, lo, hi))
        if rows is None:
            continue
        other = (
            run.attempt(check, "Second address", lambda: evidence(run, b, a, lo, hi))
            if run.deep
            else None
        )
        for x in (a, b):
            if x not in profiles:
                profiles[x] = run.attempt(
                    check, "Funding history", lambda: profile(run, x)
                )
        for m in ms:
            inspect_pair(m, rows, {x.tx for x in r.moves})
            if other is not None:
                two_hop(m, rows if a == m.frm else other, other if a == m.frm else rows)
            m.checked = all(profiles[x] is not None for x in k) and (
                not run.deep or other is not None
            )
            if not m.checked:
                continue
            origins = []
            for x, y in ((a, b), (b, a)):
                p = profiles[x]
                t = p["material"]
                if t and int(t["timeStamp"]) < m.time:
                    f = t["from"].lower()
                    origins.append(f)
                    if f == y:
                        m.signals.append(
                            "Earlier material ETH funding from counterparty"
                        )
                        m.related_payments.append(
                            dict(
                                frm=f,
                                to=x,
                                price=fmt(amount(int(t["value"]), ZERO)[0]) + " ETH",
                                time=int(t["timeStamp"]),
                                tx=t.get("hash", ""),
                                reason="Earlier material ETH funding from counterparty",
                            )
                        )
                        m.context.append(
                            f"{short(f)} funded {short(x)} · {t.get('hash', '')}"
                        )
                if p["first"] and 0 <= m.time - p["first"] < 604800:
                    m.context.append(
                        f"{short(x)} first observed within the prior week."
                    )
            if len(origins) == 2 and origins[0] == origins[1]:
                m.context.append(
                    f"Shared funding source {origins[0]}. May be a service."
                )
    n = sum(m.checked for m in sales)
    check.scope = f"{n} of {len(sales)} eligible sales with pair and funding reads. ±30 days around trades. First 50 external and 50 internal records for initial ETH, material threshold 0.01 ETH."
    if run.archive:
        check.scope += " Replay pair search covers ETH and WETH."
    if n < len(sales):
        check.gap("Wallet enrichment incomplete. See individual sale rows.")
