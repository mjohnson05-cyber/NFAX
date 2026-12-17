"""Turn an exported report into what the one-page viewer shows.

The viewer only lays this out. Every sentence a reader sees is written here or
in the checks, so wording can be reviewed in one place.
"""

import re
from collections import Counter, defaultdict
from datetime import datetime, timezone

from . import known
from .investigate import settled
from .models import utc

ZERO = "0x" + "0" * 40

# Importance order (archive/INTEGRATE_PLAN.md §4): how often a check finds something
# real, times how much it costs a buyer. Sections are then sorted by light.
ORDER = ["wash", "seller", "title", "authenticity", "history", "contract", "permanence"]
SEVERITY = {"red": 0, "yellow": 1, "gray": 2, "na": 3, "green": 3}

TITLE = {
    "history": "Provenance",
    "wash": "Trading anomalies",
    "title": "Theft",
    "authenticity": "Authenticity",
    "permanence": "Media storage",
    "contract": "Contract controls",
    "seller": "Holder screening",
}

# The question each check answers for a buyer.
ASK = {
    "history": "Is the ownership record complete?",
    "wash": "Were past prices set by independent buyers?",
    "title": "Was it ever taken without payment?",
    "authenticity": "Is this the genuine collection?",
    "permanence": "Will the artwork stay online?",
    "contract": "Can anyone change or freeze it?",
    "seller": "Who held it, and is any holder on the OFAC sanctions list?",
}

WORD = {
    "red": "High risk",
    "yellow": "Review",
    "green": "Nothing found",
    "gray": "Not checked",
    "na": "Does not apply",
}

VERDICT = {
    "red": "High risk",
    "yellow": "Needs review",
    "gray": "Incomplete",
    "green": "No issues found",
}

CLEAR = {
    "history": "Unbroken from mint to the current holder.",
    "wash": "No sale between linked wallets was found.",
    "title": "No transfer fits the pattern of a theft.",
    "authenticity": "The name imitates no major collection.",
    "permanence": "Everything loads, and the artwork is not on an ordinary website.",
    "contract": "No single wallet can change the artwork or freeze transfers.",
    "seller": "No holder is on the OFAC sanctions list, and the current holder raises no flag.",
}

# Notes that only repeat a row of the check's table.
REPEATS = re.compile(
    r"^(Published source retrieved|OpenSea collection status|Contract deployed|Contract matches the local reference"
    r"|Recorded holder|No priced sale was found|Metadata location|\w+ location: )"
    r"|at observation time\. Beneficial owner unknown|· first activity \d|addresses returned no match"
    r"|movements in \d+ transactions|^\w+ · [\d,]+ bytes · "
    r"|^(Transfer restrictions|Supply|Rendering and metadata|Roles and upgrades|Owner): "
)

GROUPS = {"metadata": "Metadata", "image": "Image", "animation_url": "Animation", "image_data": "Image"}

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

SIGNAL = {
    "Direct ETH between buyer and seller": "buyer and seller paid each other directly",
    "Shared exchange deposit address": "same exchange deposit address",
    "Connected through other wallets": "connected through other wallets",
    "Unpriced trade": "paid through a contract this report cannot price",
    "Repeated pair": "same two wallets, 3+ trades",
    "Short ownership cycle": "returned to an earlier holder",
    "Same-address settlement": "seller is the buyer",
    "Linked wallets": "wallets share a funding source",
    "Earlier funding candidate": "seller paid buyer beforehand",
    "Later reverse payment needs explanation": "seller paid buyer back afterwards",
    "Earlier material ETH funding from counterparty": "one wallet funded the other",
    "Outside buyer after linked trades": "outside buyer after linked trades",
    "New counterparty after concentrated activity": "outside buyer after linked trades",
    "Custody review": "transfer needs explanation",
}

HEX40 = re.compile(r"0x[0-9a-f]{40}$")
HEX64 = re.compile(r"0x[0-9a-f]{64}")


def short(a):
    return a[:6] + "…" + a[-4:] if a and len(a) > 15 else a


def letters(ms):
    """A, B, C... in order of first appearance. The mint address is 'Mint'."""
    out = {ZERO: "Mint"}
    n = 0
    for m in ms:
        for a in (m["frm"], m["to"]):
            if a not in out:
                out[a] = label(n)
                n += 1
    return out


def label(n):
    s = ""
    n += 1
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def dep(m):
    return bool(DEPENDENT.intersection(m["signals"]))


def strong(m):
    return bool((DEPENDENT - {"Short ownership cycle"}).intersection(m["signals"]))


def event(m):
    if m["frm"] == ZERO:
        return "Mint"
    if m["to"] == ZERO or m["to"].endswith("dead"):
        return "Burn"
    return {
        "Sale": "Sale",
        "Auction": "Auction",
        "Financed sale": "Sale (financed)",
        "Package sale": "Bundle sale",
        "Paid mint": "Mint",
    }.get(m["kind"], "Transfer")


def block(m, who):
    return dict(
        id=m["id"],
        tx=m["tx"],
        date=m["date"][:10],
        event=event(m),
        frm=who.get(m["frm"], "?"),
        to=who.get(m["to"], "?"),
        a=m["frm"],
        b=m["to"],
        time=m["time"],
        fa="" if m["frm"] == ZERO else m["frm"][:6],
        ta="" if m["to"] == ZERO else m["to"][:6],
        price=m["price"] if m["amount"] else "",
        flags=sorted({SIGNAL[s] for s in m["signals"] if s in SIGNAL and s != "Custody review"}),
        linked=strong(m),
        unpriced=settled(m) > 0,
    )


def span(seconds):
    m = seconds / 60
    if m < 120:
        return f"{m:,.0f} min"
    if m < 48 * 60:
        return f"{m / 60:,.0f} hours"
    return f"{m / 1440:,.0f} days"


def ledger(ms, who, theft=()):
    """Every transaction is a block. Groups leave the main line:
    linked: sales between linked wallets (red); trip: resold to an earlier
    holder with no money link (amber); theft: a transfer that fits the theft
    pattern and what followed it; parked: X -> Y -> X with no price either way."""
    theft = set(theft)
    items, run = [], []

    def flush():
        if not run:
            return
        pairs = Counter(tuple(sorted((who[m["frm"]], who[m["to"]]))) for m in run)
        priced = [m for m in run if m["amount"]]
        coins = {m["currency"] for m in priced}
        rng = ""
        if priced and len(coins) == 1:
            vals = sorted(float(m["amount"]) for m in priced)
            coin = coins.pop()
            rng = f"{fmt(vals[0])}–{fmt(vals[-1])} {coin}" if vals[0] != vals[-1] else f"{fmt(vals[0])} {coin}"
        tone = "linked" if any(strong(m) for m in run) else "trip"
        head = (
            f"Linked wallets · {len(run)} sale{'s' if len(run) > 1 else ''}"
            if tone == "linked"
            else f"Round trip · {len(run)} sale{'s' if len(run) > 1 else ''}"
        )
        note = (
            "Buyer and seller were connected by payments or shared funding."
            if tone == "linked"
            else "Sold back to an earlier holder within 30 days, with no money link found."
        )
        bl = [block(m, who) for m in run]
        kinds = sorted({SIGNAL[s] for m in run for s in m["signals"] if s in SIGNAL and s in DEPENDENT and s != "Short ownership cycle"})
        items.append(dict(
            short=", ".join(kinds) if tone == "linked" and kinds else "sold back within 30 days, no money link",
            type="group", tone=tone, head=head, note=note, count=len(run),
            pairs=[f"{a} ⇄ {b} × {n}" for (a, b), n in pairs.most_common(3) if n > 1],
            prices=rng,
            blocks=bl if len(bl) <= 6 else bl[:3],
            tail=bl[-2:] if len(bl) > 6 else [],
            hidden=bl[3:-2] if len(bl) > 6 else [],
        ))
        run.clear()

    i = 0
    while i < len(ms):
        m = ms[i]
        if m["id"] in theft:
            flush()
            grp = [m]
            back = next((x for x in ms[i + 1 : i + 6] if x["to"] == m["frm"] or x["id"] in theft), None)
            j = i + 1
            while j < len(ms) and (ms[j]["id"] in theft or (back and ms[j] is back)) and len(grp) < 4:
                grp.append(ms[j])
                j += 1
            returned = next((x for x in grp[1:] if x["to"] == m["frm"]), None)
            resold = next((x for x in grp[1:] if x["amount"]), None)
            note = "Left the holder unpaid, in a transaction the holder did not submit."
            if returned:
                note += f" Returned {span(returned['time'] - m['time'])} later: a recovery or a reversed theft."
            elif resold:
                note += f" Resold {span(resold['time'] - m['time'])} later."
            short = "no payment to the holder; signed by another address" + (
                f"; returned after {span(returned['time'] - m['time'])}" if returned else f"; resold after {span(resold['time'] - m['time'])}" if resold else "")
            items.append(dict(type="group", tone="theft", head="Theft pattern", note=note, short=short, pairs=[], prices="",
                              blocks=[block(x, who) for x in grp], tail=[], hidden=[]))
            i = j
            continue
        n = ms[i + 1] if i + 1 < len(ms) else None
        paid = settled
        if (n and not dep(m) and not m["amount"] and not n["amount"] and not paid(m) and not paid(n) and n["frm"] == m["to"]
                and n["to"] == m["frm"] and ZERO not in (m["frm"], m["to"]) and n["id"] not in theft):
            flush()
            items.append(dict(type="group", tone="parked", head=f"Parked · {span(n['time'] - m['time'])}",
                              short=f"out and back in {span(n['time'] - m['time'])}, no price either way",
                              note=f"Moved to {who[m['to']]} and back unpaid, as with a second wallet, a vault or a loan. With no price, it cannot inflate the price on its own.",
                              pairs=[], prices="", blocks=[block(m, who), block(n, who)], tail=[], hidden=[]))
            i += 2
            continue
        if dep(m):
            run.append(m)
        else:
            flush()
            items.append(dict(type="block", **block(m, who)))
        i += 1
    flush()
    out, plain = [], []
    for it in items + [None]:
        if it is not None and it["type"] == "block" and not it["flags"]:
            plain.append(it)
            continue
        if len(plain) > 10:
            out += plain[:4] + [dict(type="gap", hidden=plain[4:-3])] + plain[-3:]
        else:
            out += plain
        plain = []
        if it is not None:
            out.append(it)
    return out


def fmt(x):
    s = f"{x:,.4f}".rstrip("0").rstrip(".")
    return s


def graph(r, who, extra=()):
    """Only the wallets a finding is about: linked wallets, their funders, and
    the parties to any theft-pattern transfer. The ledger carries the rest."""
    ms = r["movements"]
    keep = {w for c in r.get("clusters", []) for w in c["wallets"]} | set(extra)
    if not keep:
        return dict(nodes=[], edges=[], funders=[])
    nodes, seen = [], set()
    clustered = {w for c in r.get("clusters", []) for w in c["wallets"]}
    for m in ms:
        for a in (m["frm"], m["to"]):
            if a in keep and a not in seen:
                seen.add(a)
                nodes.append(dict(id=a, letter=who[a], short="" if a == ZERO else short(a),
                                  linked=a in clustered, holder=a == r.get("holder")))
    edges = {}
    for i, m in enumerate(ms):
        if m["frm"] not in seen or m["to"] not in seen:
            continue
        k = (m["frm"], m["to"])
        e = edges.setdefault(k, dict(frm=m["frm"], to=m["to"], count=0, first=i + 1, linked=False))
        e["count"] += 1
        e["linked"] = e["linked"] or strong(m)
        e["price"] = m["price"] if m["amount"] else e.get("price", "")
    funders = {}
    for c in r.get("clusters", []):
        for x in c["links"]:
            if x["reason"] == "shared" and x["via"]:
                f = funders.setdefault(x["via"], dict(id=x["via"], short=short(x["via"]), wallets=set()))
                f["wallets"].update((x["a"], x["b"]))
            elif x["reason"] == "funded":
                f = funders.setdefault(x["a"], dict(id=x["a"], short=short(x["a"]), wallets=set()))
                f["wallets"].add(x["b"])
    return dict(
        nodes=nodes,
        edges=list(edges.values()),
        funders=[dict(f, wallets=sorted(f["wallets"]), letter=who.get(f["id"], "")) for f in funders.values()],
    )


def evidence(ids, moves, who):
    out = []
    for x in ids:
        if x in moves:
            m = moves[x]
            out.append(dict(
                text=f"{m['date'][:10]} · {who.get(m['frm'], '?')} → {who.get(m['to'], '?')}" + (f" · {m['price']}" if m["amount"] else ""),
                url="https://etherscan.io/tx/" + m["tx"],
            ))
        elif isinstance(x, str) and HEX40.match(x):
            out.append(dict(text=(who[x] + " · " if x in who and x != ZERO else "") + short(x),
                            url="https://etherscan.io/address/" + x))
        elif isinstance(x, str) and HEX64.fullmatch(x):
            out.append(dict(text="tx " + short(x), url="https://etherscan.io/tx/" + x))
        elif isinstance(x, str) and x.startswith("https://"):
            out.append(dict(text=x[:60], url=x))
    return out[:12]


ADDR = re.compile(r"0x[0-9a-f]{40}(?![0-9a-f])")


def named(text, who):
    """Full addresses in a check's text become wallet letters, or short form."""
    return ADDR.sub(lambda x: who.get(x.group(0)) if x.group(0) in who and x.group(0) != ZERO else short(x.group(0)), text)


TAGGED = ("Linked by",)


def tables(c, moves, who):
    """The check's decision table, grouped. A group named by a movement id is
    one transfer, shown with its ledger blocks."""
    groups = {}
    for t in c.get("tests", []):
        g = groups.setdefault(t["group"], dict(title=GROUPS.get(t["group"], t["group"]), rows=[], blocks=[]))
        links = [] if t["group"] in moves else evidence(t["ids"], moves, who)
        observed = named(str(t["observed"]), who)
        row = dict(name=named(t["name"], who), observed=observed, result=t["result"], links=links[:3])
        if t["name"] in TAGGED or t["group"] in ("How the holders are connected", "Who the wallets are"):
            row["tags"] = [x for x in observed.split(" · ") if x]
        g["rows"].append(row)
        if t["group"] in moves:
            for x in t["ids"]:
                if x in moves and x not in [b["id"] for b in g["blocks"]]:
                    g["blocks"].append(block(moves[x], who))
    for k, g in groups.items():
        if k in ("Current holder", "Seller"):
            a = next((x for t in c.get("tests", []) if t["group"] == k for x in t["ids"] if isinstance(x, str) and HEX40.match(x)), "")
            if a:
                g["title"] = f"{k} · {who.get(a, '')}" if who.get(a) else f"{k} · {short(a)}"
                # the group title names the wallet; a link to it on every row is noise
                own = "https://etherscan.io/address/" + a
                for row in g["rows"]:
                    row["links"] = [x for x in row["links"] if x["url"] != own]
        if k in moves:
            m = moves[k]
            g["title"] = f"{m['date'][:10]} · {who.get(m['frm'], '?')} → {who.get(m['to'], '?')}"
            g["blocks"].sort(key=lambda b: (b["date"], b["id"]))
    return list(groups.values())


def clear(key, c):
    if key == "authenticity":
        row = next((t for t in c.get("tests", []) if t["name"] == "Matches a reference contract" and t["result"] == "pass"), None)
        if row:
            return f"This is the {str(row['observed']).removeprefix('yes, the ')}."
    return CLEAR[key]


PART = {"Deposit test": "The exchange-deposit check", "Counterparty type": "Whether each counterparty is a contract", "Holder code": "Whether the holder is a contract", "Historical holder code": "Whether the holder was a contract"}


def limit(x):
    """A gap as a sentence: "what · cause" pairs read as plain English; bare part names and pointers go."""
    x = x.rstrip(". ")
    if " " not in x or x.startswith("See "):
        return ""
    what, _, cause = x.partition(" · ")
    if not cause:
        return x
    what = PART.get(what, what[:1].upper() + what[1:])
    if "Offline" in cause:
        return f"{what} is not in the saved case data"
    return f"{what} could not be read"


def gray_reason(c):
    """Why a check could not run, in words. Gaps read "what · cause"; failures name only the part."""
    for x in c.get("gaps", []) + (c.get("failures") or []):
        x = x.rstrip(". ")
        what, _, cause = x.partition(" · ")
        what = what[0].lower() + what[1:] if what[:2] != what[:2].upper() else what
        if "Offline" in cause:
            return f"the {what} is not in the saved case data"
        if cause:
            return f"the {what} could not be read"
        if x and x != what:
            return x
    parts = c.get("failures") or []
    return ("could not read the " + " and ".join(parts)) if parts else "no usable records"


def section(c, moves, who):
    key = c["key"]
    light = c.get("light") or "gray"
    word = WORD["na"] if c.get("state") == "Inapplicable" else WORD[light]
    rank = {"Priority": 0, "Review": 1, "Context": 2}
    fs = sorted(c["findings"], key=lambda f: rank.get(f["level"], 3))
    lead = next((f for f in fs if f["level"] in ("Priority", "Review")), None)
    if lead:
        finding = lead["text"]
    elif light == "gray" and not c.get("failures") and fs:
        finding = fs[0]["text"]
    elif light == "gray":
        finding = "Could not be checked: " + gray_reason(c) + "."
    else:
        finding = clear(key, c)
    finding = named(finding, who)
    points = [named(f["text"], who) for f in fs
              if f is not lead and f["text"] and not REPEATS.search(f["text"]) and named(f["text"], who) != finding][:6]
    ev = evidence(lead["evidence"], moves, who) if lead else []
    limits = [y for y in dict.fromkeys(limit(x) for x in (c.get("failures") or []) + c["gaps"]) if y][:6]
    return dict(
        key=key, title=TITLE[key], ask=ASK[key], light=light, word=word, finding=finding,
        points=points, evidence=ev, tables=tables(c, moves, who), limits=limits,
    )


PAY = {
    "Earlier funding candidate": "seller paid the buyer before the sale",
    "Later reverse payment needs explanation": "seller paid the buyer back after the sale",
    "Earlier material ETH funding from counterparty": "one wallet funded the other",
}


def tone_of(b):
    if b["event"] == "Mint":
        return "mint"
    if b["event"] == "Burn":
        return "burn"
    return "sale" if b["price"] else "paid" if b.get("unpriced") else "xfer"


def timeline(r, items, who):
    """One figure: wallets are columns, time runs down. NFT moves, payments
    between linked wallets and the funding that links them are all rows."""
    rows = []

    def nft(b, tone=None, band=None):
        return dict(kind="nft", tone=tone or ("linked" if b["linked"] else tone_of(b)), time=b["time"], date=b["date"],
                    a=b["a"], b=b["b"], event=b["event"], price=b["price"], tx=b["tx"], band=band)

    def gap(hidden, band=None):
        hs = [x if "kind" in x else nft(x, x.get("__tone"), band) for x in hidden]
        return dict(kind="gap", tone=band["tone"] if band else "xfer", time=hs[0]["time"], t1=hs[-1]["time"],
                    a=hs[0]["a"], b=hs[-1]["b"], hidden=hs, band=band,
                    pairs=band["pairs"] if band else [])

    for n, it in enumerate(items):
        if it["type"] == "block":
            rows.append(nft(it))
        elif it["type"] == "gap":
            rows.append(gap(it["hidden"]))
        else:
            band = dict(id=n, tone=it["tone"], head=it["head"], note=it.get("short", ""), pairs=it["pairs"], prices=it["prices"])
            tone = {"linked": "linked", "trip": "trip", "theft": "theft", "parked": "parked"}[it["tone"]]
            rows += [nft(b, tone if b["price"] or b.get("unpriced") or tone in ("theft", "parked") else tone_of(b), band) for b in it["blocks"]]
            if it["hidden"]:
                rows.append(gap([dict(x, __tone=tone) for x in it["hidden"]], band))
            rows += [nft(b, tone, band) for b in it["tail"]]
            rows[-1 - len(it["tail"]) - (1 if it["hidden"] else 0) - len(it["blocks"]) + 1]["first"] = True

    extra, seen = [], set()
    for m in r["movements"]:
        if not strong(m):
            continue
        for x in m.get("related_payments") or []:
            k = (x.get("tx"), x.get("frm"), x.get("to"))
            if k in seen or not x.get("time"):
                continue
            seen.add(k)
            extra.append(dict(kind="pay", tone="pay", time=int(x["time"]), date=datetime.fromtimestamp(int(x["time"]), timezone.utc).strftime("%Y-%m-%d"),
                              a=x["frm"].lower(), b=x["to"].lower(), price=x["price"], tx=x.get("tx", ""),
                              event=PAY.get(x.get("reason"), "payment between the wallets")))
    funders = {}
    for c in r.get("clusters", []):
        for f in c.get("funding", []):
            if not f.get("time"):
                continue
            eth = fmt(int(f["wei"]) / 1e18) + " ETH"
            if f["funder"] not in who:
                funders.setdefault(f["funder"], f"F{len(funders) + 1}")
            extra.append(dict(kind="fund", tone="fund", time=f["time"], date=datetime.fromtimestamp(f["time"], timezone.utc).strftime("%Y-%m-%d"),
                              a=f["funder"], b=f["wallet"], price=eth, tx=f["tx"],
                              event="common funder: first ETH" if f["shared"] else "first ETH came from this trading wallet"))
    funded = {e["tx"] for e in extra if e["kind"] == "fund"}
    extra = [e for e in extra if not (e["kind"] == "pay" and e["tx"] in funded)]
    for e in sorted(extra, key=lambda e: e["time"]):
        for i, row in enumerate(rows):
            inside = row["kind"] == "gap" and row["time"] <= e["time"] <= row["t1"]
            if inside and row["band"] and {e["a"], e["b"]} & ({x["a"] for x in row["hidden"]} | {x["b"] for x in row["hidden"]}):
                row["hidden"].append(e)
                row["hidden"].sort(key=lambda x: x["time"])
                break
            if row["time"] > e["time"] or inside:
                rows.insert(i, e)
                break
        else:
            rows.append(e)
    for row in rows:
        if row["kind"] == "gap":
            row["count"] = sum(1 for x in row["hidden"] if x["kind"] == "nft")
            row["moneys"] = sum(1 for x in row["hidden"] if x["kind"] != "nft")
    clustered = {w for c in r.get("clusters", []) for w in c["wallets"]}
    sanctioned = {}
    for c in r["checks"]:
        if c["key"] == "seller":
            for t in c.get("tests", []):
                if t["group"] == "Sanctions match":
                    for a in t["ids"]:
                        sanctioned[a] = t["observed"]
    lanes = {}
    for a, l in who.items():
        lanes[a] = dict(label=l, addr=a, kind="mint" if a == ZERO else "wallet", linked=a in clustered,
                        holder=a == r.get("holder"), ofac=sanctioned.get(a, ""))
    for a, l in funders.items():
        lanes[a] = dict(label=l, addr=a, kind="funder", linked=False, holder=False, ofac=sanctioned.get(a, ""),
                        name=known.MIXERS.get(a, ""))
    return dict(rows=rows, lanes=lanes)


def network(r, tl):
    """Everything the figure needs, each wallet once: the moves with their tone,
    and per cluster the trades, payments and funding aggregated by wallet pair."""
    tone = {}
    for row in tl["rows"]:
        for x in [row] + row.get("hidden", []):
            if x["kind"] == "nft":
                tone[x["tx"], x["a"], x["b"]] = x["tone"]
    moves = []
    for m in r["movements"]:
        moves.append(dict(a=m["frm"], b=m["to"], date=m["date"][:10], time=m["time"], tx=m["tx"],
                          price=(f'{fmt(float(m["amount"]))} {m.get("currency") or ""}'.strip() if m["amount"] else ""), amount=float(m["amount"]) if m["amount"] else 0,
                          coin=m.get("currency") or "", tone=tone.get((m["tx"], m["frm"], m["to"]), "sale" if m["amount"] else "paid" if settled(m) else "xfer")))
    # groups of linked wallets: funding clusters, joined with wallets the wash check linked by trades
    groups = [(set(c["wallets"]), list(c.get("funding", []))) for c in r.get("clusters", [])]
    groups += [({m["a"], m["b"]}, []) for m in moves if m["tone"] == "linked" and m["a"] != m["b"]]
    merged = []
    for w, f in groups:
        for g in [g for g in merged if g[0] & w]:
            merged.remove(g)
            w, f = w | g[0], g[1] + f
        merged.append((w, f))
    order = {}
    for m in moves:
        order.setdefault(m["a"], len(order)), order.setdefault(m["b"], len(order))
    clusters = []
    for w, fund in merged:
        if len(w) < 2:
            continue
        c = dict(wallets=sorted(w, key=lambda x: order.get(x, 1e9)), funding=fund)
        mem = set(c["wallets"])
        pairs = {}
        for m in moves:
            if m["a"] in mem and m["b"] in mem and m["a"] != m["b"]:
                k = tuple(sorted((m["a"], m["b"])))
                p = pairs.setdefault(k, dict(a=k[0], b=k[1], n=0, prices={}, first=m["date"], last=m["date"]))
                p["n"] += 1
                p["last"] = m["date"]
                p["sales"] = p.get("sales", 0) + (1 if m["amount"] else 0)
                if m["amount"]:
                    p["prices"].setdefault(m["coin"], []).append(m["amount"])
        for p in pairs.values():
            spans = []
            for coin, v in p.pop("prices").items():
                spans.append(f"{fmt(min(v))}–{fmt(max(v))} {coin}" if min(v) != max(v) else f"{fmt(v[0])} {coin}")
            p["range"] = ", ".join(spans)
        pays, seen = {}, set()
        for m in r["movements"]:
            for x in m.get("related_payments") or []:
                f, t = x["frm"].lower(), x["to"].lower()
                if f not in mem or t not in mem or x.get("tx") in seen:
                    continue
                seen.add(x.get("tx"))
                g = pays.setdefault((f, t), dict(a=f, b=t, n=0, sums={}, kinds=set(), first=None))
                g["n"] += 1
                amt, _, coin = x["price"].partition(" ")
                g["sums"][coin] = g["sums"].get(coin, 0) + float(amt.replace(",", ""))
                g["kinds"].add(PAY.get(x.get("reason"), "payment"))
                d = datetime.fromtimestamp(int(x["time"]), timezone.utc).strftime("%Y-%m-%d") if x.get("time") else ""
                g["first"] = min(filter(None, [g["first"], d])) if d else g["first"]
        funding = []
        for f in c.get("funding", []):
            if f["tx"] in seen:
                continue
            funding.append(dict(a=f["funder"], b=f["wallet"], eth=fmt(int(f["wei"]) / 1e18) + " ETH", shared=f["shared"],
                                date=datetime.fromtimestamp(f["time"], timezone.utc).strftime("%Y-%m-%d") if f.get("time") else "", tx=f["tx"]))
            seen.add(f["tx"])
        # a payment that was also the wallet's first funding is shown once, as funding
        clusters.append(dict(
            members=c["wallets"],
            pairs=list(pairs.values()),
            payments=[dict(a=g["a"], b=g["b"], n=g["n"], total=", ".join(f"{fmt(v)} {k}" for k, v in g["sums"].items()),
                           kinds=sorted(g["kinds"]), first=g["first"]) for g in pays.values()],
            funding=funding,
        ))
    return dict(moves=moves, clusters=clusters)


def view(r):
    ms = r["movements"]
    who = letters(ms)
    moves = {m["id"]: m for m in ms}
    checks = {c["key"]: c for c in r["checks"]}
    sections = [section(checks[k], moves, who) for k in ORDER if k in checks]
    # problems first: red, yellow, then not assessed, then clear; ties keep ORDER
    sections.sort(key=lambda x: SEVERITY.get(x["light"], 2))
    for sec in sections:
        if sec["key"] == "history" and not sec["tables"] and ms:
            mint = next((m for m in ms if m["frm"] == ZERO), None)
            gaps = sum(1 for a, b in zip(ms, ms[1:]) if b["frm"] != a["to"])
            last = ms[-1]
            rows = [
                dict(name="Transfers recorded", observed=f"{len(ms)} in {len({m['tx'] for m in ms})} transactions", result="info", links=[]),
                dict(name="Minted", observed=(mint["date"][:10] + f" to {who[mint['to']]}") if mint else "mint not in the records", result="pass" if mint else "na", links=[]),
                dict(name="Breaks in the chain (receiver ≠ next sender)", observed=str(gaps), result="flag" if gaps else "pass", links=[]),
                dict(name="Current holder", observed="burned" if last["to"] == ZERO or last["to"].endswith("dead") else who[last['to']], result="flag" if last["to"] == ZERO or last["to"].endswith("dead") else "info", links=evidence([last["to"]], moves, who)),
            ]
            sec["tables"] = [dict(title="", rows=rows, blocks=[])]
    theft = [x for f in checks.get("title", {}).get("findings", []) if f["level"] in ("Priority", "Review")
             for x in f["evidence"] if x in moves]
    parties = {a for x in theft for a in (moves[x]["frm"], moves[x]["to"])} - {ZERO}
    overall = r.get("overall") or "gray"
    worst = next((s for s in sections if s["light"] == overall), None)
    if worst and overall in ("red", "yellow", "gray"):
        headline = re.split(r"(?<=\.)\s+(?=[A-Z0-9])", worst["finding"], maxsplit=1)[0]
        if overall == "gray":
            headline = f"{worst['title']} {headline[0].lower() + headline[1:]}"
    else:
        skipped = [s["title"] for s in sections if s["word"] == WORD["na"]]
        headline = "No check found a problem." + (f" {' and '.join(skipped)} did not apply." if skipped else "")
    sales = [m for m in ms if m["amount"] and m["frm"] != ZERO]
    return dict(
        connections=connections(r, who),
        escalation=r.get("escalation") or {},
        overall=overall,
        verdict=VERDICT[overall],
        headline=headline,
        lead=worst["key"] if worst and overall != "green" else "",
        tiles=[dict(key=s["key"], title=s["title"], ask=s["ask"], light=s["light"], word=s["word"]) for s in sections],
        sections=sections,
        ledger=(led := ledger(ms, who, theft)),
        timeline=(tl := timeline(r, led, who)),
        network=network(r, tl),
        graph=graph(r, who, parties),
        stats=dict(transfers=len(ms), sales=len(sales), linked=sum(strong(m) for m in sales),
                   wallets=len([a for a in who if a != ZERO])),
        wallets=[dict(letter=v, address=k) for k, v in who.items() if k != ZERO],
        rows=[dict(block(m, who), kind=m["kind"], venue=m.get("venue", "")) for m in ms],
    )


LINK = {
    "direct": "ETH sent directly between them",
    "deposit": "paid into the same exchange deposit address",
    "nft": "NFT handed over with no payment",
    "path": "ETH passed through one private wallet",
    "funder": "funded by the same private wallet",
    "exit": "paid out to the same private wallet",
}

VIA = {  # what a wallet in between does, for the figure's outer nodes
    "funder": "funded both",
    "exit": "paid by both",
    "path": "passed ETH between them",
    "deposit": "exchange deposit address used by both",
}


def connections(r, who):
    """The links between wallets that held the NFT, the wallets in between, and
    the names wallets published, shaped for the figure."""
    inv = r.get("investigation") or {}
    if not inv.get("read"):
        return dict(links=[], names={}, via={})
    others = inv.get("others", {})
    links = [dict(a=x["a"], b=x["b"], kind=x["kind"], strength=x["strength"], what=LINK[x["kind"]], n=x["n"],
                  via=x["via"], via_label=(others.get(x["via"], {}).get("label", "") if x["via"] else ""),
                  note=x.get("note", ""), txs=x["txs"]) for x in inv.get("links", [])]
    via = {}
    for x in links:
        if not x["via"]:
            continue
        v = via.setdefault(x["via"], dict(addr=x["via"], label=x["note"] or x["via_label"] or "private wallet", roles=[], wallets=[]))
        if VIA[x["kind"]] not in v["roles"]:
            v["roles"].append(VIA[x["kind"]])
        for a in (x["a"], x["b"]):
            if a not in v["wallets"]:
                v["wallets"].append(a)
    names = inv.get("names", {})
    return dict(
        links=links,
        via=via,
        names={a: dict(n, opensea=n.get("name", ""), name=n.get("ens") or n.get("name") or "") for a, n in names.items()},
    )
