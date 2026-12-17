"""Separate price independence from activity and intent."""

from collections import defaultdict
from decimal import Decimal
from statistics import median

from ..chain import ZERO
from ..models import fmt, short
from .. import cluster
from ..wallets import deepen



SIGNAL_WORDS = {
    "Custody review": "fits the theft pattern (see Theft)",
    "Short ownership cycle": "part of a quick round trip",
    "Linked wallets": "between linked wallets",
    "Repeated pair": "the same two wallets traded again",
    "Same-address settlement": "the seller is also the buyer",
    "Marketplace amount or currency differs": "the marketplace shows a different price",
    "Outside buyer after linked trades": "an outside buyer right after linked sales",
    "New counterparty after concentrated activity": "an outside buyer right after linked sales",
}

def episodes(ms, check):
    seen = {}
    pairs = defaultdict(list)
    reversed_pair = set()
    patterns = set()
    prior = {}
    for i, m in enumerate(ms):
        if i and ms[i - 1].to != m.frm:
            seen.clear()
            prior.clear()
        if m.frm == ZERO or m.to == ZERO:
            seen.clear()
            prior.clear()
            pairs.clear()
        if m.sale and m.frm != ZERO:
            if m.frm == m.to:
                m.signals.append("Same-address settlement")
                check.add(
                    "The seller and buyer are the same address.",
                    "Context",
                    [m.id],
                    "Inferred",
                )
            else:
                k = tuple(sorted((m.frm, m.to)))
                ps = pairs[k]
                ps.append(m)
                if len(ps) == 3:
                    for x in ps:
                        x.signals.append("Repeated pair")
                if len(ps) >= 3:
                    patterns.add(k)
                    if len(ps) > 3:
                        m.signals.append("Repeated pair")
                earlier = prior.get(m.frm)
                if (
                    earlier
                    and len(earlier) >= 3
                    and earlier[-1].frm != m.to
                    and earlier[-1].to != m.to
                    and m.amount
                    and m.time - earlier[-1].time <= 30 * 86400
                ):
                    vals = [
                        Decimal(x.amount)
                        for x in earlier
                        if x.amount and x.currency == m.currency
                    ]
                    if (
                        len(vals) >= 3
                        and median(vals) > 0
                        and Decimal(m.amount) > 2 * median(vals)
                    ):
                        m.signals.append("New counterparty after concentrated activity")
                        check.add(
                            f"{len(earlier)} sales within one pair came before a {m.price} sale to a new buyer.",
                            "Context",
                            [earlier[0].id, earlier[-1].id, m.id],
                            "Inferred",
                            "Compare sales outside this group. Intent is unknown.",
                        )
                prior[m.frm] = prior[m.to] = ps
        if m.to in seen and m.frm != m.to and m.to != ZERO:
            j = seen[m.to]
            span = i - j
            elapsed = m.time - ms[j + 1].time
            if span >= 2:
                m.context.append(
                    f"Returned to an earlier holder after {span} movements."
                )
                if span <= 8 and elapsed <= 30 * 86400:
                    cycle = ms[j + 1 : i + 1]
                    paid = [x for x in cycle if x.sale]
                    if len(paid) >= 2 and len({x.tx for x in paid}) > 1:
                        for x in paid:
                            if "Short ownership cycle" not in x.signals:
                                x.signals.append("Short ownership cycle")
                        if len(reversed_pair) < 4:
                            tag = tuple(sorted({x.to for x in cycle}))
                            if tag not in reversed_pair:
                                reverse = " and ".join(x.price for x in paid[:3])
                                check.add(
                                    f"Returned to {m.to} within {elapsed // 60:,} min {elapsed % 60} sec, after sales at {reverse}."
                                    if elapsed < 7200 else f"Returned to {m.to} within {elapsed / 3600:,.0f} hours, after sales at {reverse}.",
                                    "Context",
                                    [x.id for x in cycle],
                                    "Inferred",
                                    "Check both transfers and sales to other buyers.",
                                )
                                reversed_pair.add(tag)
        seen[m.to] = i
    for k in sorted(patterns):
        rows = [m for m in ms if m.sale and tuple(sorted((m.frm, m.to))) == k]
        check.add(
            f"{len(rows)} sales between {k[0]} and {k[1]}.",
            "Context",
            [m.id for m in rows],
            "Inferred",
        )


DEPENDENT = {
    "Direct ETH between buyer and seller",
    "Shared exchange deposit address",
    "Repeated pair",
    "Short ownership cycle",
    "Same-address settlement",
    "Linked wallets",
    "Earlier funding candidate",
    "Later reverse payment needs explanation",
    "Earlier material ETH funding from counterparty",
}


PHRASE = {
    "Direct ETH between buyer and seller": "direct payments",
    "Shared exchange deposit address": "shared deposit address",
    "Repeated pair": "repeat trades",
    "Short ownership cycle": "round trips",
    "Same-address settlement": "self-trades",
    "Linked wallets": "shared funding",
    "Earlier funding candidate": "seller paid buyer",
    "Later reverse payment needs explanation": "seller paid buyer",
    "Earlier material ETH funding from counterparty": "seller paid buyer",
}


def dependent(m):
    return bool(DEPENDENT.intersection(m.signals))


def strong(m):
    """A round trip alone is medium evidence: traders legitimately sell into a
    bid and buy back. Every other signal ties buyer and seller together."""
    return bool((DEPENDENT - {"Short ownership cycle"}).intersection(m.signals))


VERDICT_TESTS = ("Priced sales", "Trades this report cannot price", "Sales between linked wallets", "Trades between linked wallets", "Linked by",
                 "Latest sale is linked", "Latest trade is linked", "Outside buyer right after linked sales",
                 "Connected only through other wallets", "Round trips, no money link")


def reverdict(r, c):
    """Decide again after new evidence was added to the trades."""
    c.findings = [f for f in c.findings if not f.get("verdict")]
    c.tests = [t for t in c.tests if t["name"] not in VERDICT_TESTS]
    verdict(r, c)


def verdict(r, c):
    """Red: the prices a buyer would rely on were set between linked wallets:
    the most recent trade, most of the trades, or the price an outside buyer
    paid right after a run of linked trades. Yellow: any linked trade, a sale
    between wallets connected only through other wallets, or a round trip back
    to an earlier holder with no money link. Trades include unpriced trades
    through a contract this report cannot decode, once the wider search found them."""
    sales = [m for m in r.sales if m.frm != ZERO]
    unpriced = [m for m in r.moves if "Unpriced trade" in m.signals]
    keep = {id(m) for m in sales + unpriced}
    trades = [m for m in r.moves if id(m) in keep]
    word = "trades" if unpriced else "sales"
    dep = [m for m in trades if strong(m)]
    chained = [m for m in trades if "Connected through other wallets" in m.signals and not strong(m)]
    trips = [m for m in trades if dependent(m) and not strong(m) and m not in chained]
    pumped = []
    for i, m in enumerate(trades):
        if dependent(m) or not m.amount:
            continue
        before = [
            x for x in trades[:i] if strong(x) and 0 <= m.time - x.time <= 90 * 86400
        ]
        if len(before) >= 2 and m.frm in {a for x in before for a in (x.frm, x.to)}:
            pumped.append((m, before))
            if "Outside buyer after linked trades" not in m.signals:
                m.signals.append("Outside buyer after linked trades")
    # "Latest" is about the last price a buyer can see, so only priced sales count.
    last = sales[-1] if sales else None
    price = lambda m: m.price if m.amount else "price not decoded"
    kinds = sorted({PHRASE[s] for m in dep for s in m.signals if s in DEPENDENT and s != "Short ownership cycle"})
    c.test("Priced sales", len(sales), "info")
    if unpriced:
        c.test("Trades this report cannot price", f"{len(unpriced)}, paid in ETH through an undecoded contract", "info", [m.id for m in unpriced[:3]])
    c.test(f"{word.capitalize()} between linked wallets", f"{len(dep)} of {len(trades)}", "flag" if dep else "pass", [m.id for m in dep])
    if dep:
        c.test("Linked by", " · ".join(kinds), "flag")
    c.test("Latest sale is linked", "yes" if last in dep else "no", "flag" if last in dep else "pass", [last.id] if last else [])
    c.test("Outside buyer right after linked sales", f"yes, {pumped[-1][0].price}" if pumped else "no", "flag" if pumped else "pass", [pumped[-1][0].id] if pumped else [])
    if chained:
        c.test("Connected only through other wallets", len(chained), "flag", [m.id for m in chained])
    c.test("Round trips, no money link", len(trips), "flag" if trips else "pass", [m.id for m in trips])
    if not dep and not trips and not chained:
        return
    level = "Review"
    parts = []
    ids = [m.id for m in dep + chained + trips]
    if dep:
        head = f"{len(dep)} of {len(trades)} {word} were between linked wallets"
        n_up = sum(1 for m in dep if not m.amount)
        if len(dep) * 2 >= len(trades) and len(trades) >= 2:
            level = "Priority"
        if last in dep:
            head += f", including the latest sale at {price(last)}"
            level = "Priority"
        parts.append(head + ".")
        if n_up:
            parts.append(f"{n_up} of them went through a contract NFAX cannot decode, so their prices are unknown.")
        if pumped:
            m, before = pumped[-1]
            parts.append(
                f"Right after {len(before)} linked {word}, an outside buyer paid {m.price}."
            )
            ids.append(m.id)
            level = "Priority"
        parts.append("Those prices are not independent evidence of value." if n_up < len(dep)
                     else "They add volume, but no public price.")
        if level == "Priority":
            parts.append("This is the pattern of wash trading.")
    if chained:
        parts.append(
            f"{len(chained)} sale{'s were' if len(chained) > 1 else ' was'} between wallets connected only indirectly, through a shared funder or a wallet in between. "
            "This is weaker evidence than a direct payment."
        )
    if trips:
        parts.append(
            f"{len(trips)} sale{'s' if len(trips) > 1 else ''} sent the NFT back to an earlier holder within 30 days. No money link was found."
        )
    c.findings.insert(
        0,
        dict(text=" ".join(parts), level=level, evidence=ids, certainty="Inferred", next_step="", verdict=True),
    )


def distinct_sales(rows, currency, when, exclude=()):
    """Newest first, at most one sale per wallet and transaction."""
    used = set(exclude)
    txs = set()
    for m in reversed(rows):
        if (
            m.usable
            and m.currency == currency
            and 0 < when - m.time <= 180 * 86400
            and m.tx not in txs
            and not used.intersection((m.frm, m.to))
        ):
            used.update((m.frm, m.to))
            txs.add(m.tx)
            yield m


def run(scan, r, c):
    if r.standard != "ERC721":
        c.state = "Unsupported"
        c.gap("Unique-token price cycles require a single-owner ledger.")
        return
    episodes(r.moves, c)
    if r.section("history").gaps:
        c.gap("History or settlement gaps limit comparisons.")
    if not r.sales:
        if not r.moves:
            c.gap("No movements available for price analysis.")
            return
        c.state = "Inapplicable"
        c.add("No priced sale was found, so there are no prices to test.")
        return
    deepen(scan, r, c)
    cluster.build(scan, r, c)
    verdict(r, c)
    reviewed = []
    for m in r.sales:
        if m.signals and not any(m.id in f["evidence"] for f in c.findings):
            c.add(f"The {m.price} sale: {', '.join(SIGNAL_WORDS.get(s, s.lower()) for s in m.signals)}.", "Context", [m.id], "Inferred")
        if m.amount and Decimal(m.amount) > 0:
            prior = list(distinct_sales(reviewed, m.currency, m.time, (m.frm, m.to)))
            if len(prior) >= 3:
                vals = [Decimal(x.amount) for x in prior]
                m.context.append(
                    f"{len(vals)} earlier candidates in 180 days · median {fmt(median(vals))} {m.currency} · range {fmt(min(vals))}–{fmt(max(vals))}"
                )
            else:
                m.context.append(
                    "Insufficient independent observations for a price baseline."
                )
            if m.usable:
                reviewed.append(m)
    ask = r.offer.get("ask") or r.offer.get("listing_price")
    if ask:
        import time

        raw, coin = ask.replace(",", "").split()
        currency = next(
            (m.currency for m in reviewed if m.currency.upper() == coin.upper()), coin
        )
        sample = list(
            distinct_sales(
                reviewed,
                currency,
                int(time.time()),
                (r.owner, r.offer.get("seller"), r.offer.get("maker")),
            )
        )
        if len(sample) >= 3:
            mid = median([Decimal(m.amount) for m in sample])
            c.add(
                f"Ask of {ask} is {fmt(round(Decimal(raw) / mid * 100, 2))}% of the median {fmt(mid)} {currency} across {len(sample)} wallet-disjoint sales in the last 180 days. Wallet ownership remains unknown.",
                "Context",
                [m.id for m in sample],
                "Inferred",
                "Compare sale terms and dates before relying on this reference.",
            )
        else:
            c.add(
                f"Ask of {ask} · fewer than three same-currency candidates with distinct wallets in the last 180 days. No asking-price baseline.",
                certainty="Unknown",
            )
    c.add(
        f"{len(r.sales)} sale{'s' if len(r.sales) != 1 else ''} found; {sum(x.usable for x in r.sales)} usable as price comparison{'s' if sum(x.usable for x in r.sales) != 1 else ''}."
    )
