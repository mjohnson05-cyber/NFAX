"""Prepare the report data used by the viewer."""

import re
from datetime import datetime, timezone

from . import known
from .investigate import settled

ZERO = "0x" + "0" * 40

# Break severity ties by how often the check flags a problem and what it could cost a buyer.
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


def transfer_tones(moves, theft):
    tones = {}
    run = []

    def mark(move, tone):
        tones[move["tx"], move["frm"], move["to"]] = tone

    def flush():
        tone = "linked" if any(strong(m) for m in run) else "trip"
        for i, m in enumerate(run):
            # After the first three transfers in a long run, color the whole sequence.
            grouped = len(run) > 6 and i >= 3
            mark(m, tone if grouped or (m["amount"] and m["price"]) or settled(m) else tone_of(m))
        run.clear()

    i = 0
    while i < len(moves):
        m = moves[i]
        if m["id"] in theft:
            flush()
            mark(m, "theft")
            back = next((x for x in moves[i + 1 : i + 6] if x["to"] == m["frm"] or x["id"] in theft), None)
            start = i
            i += 1
            while i < min(len(moves), start + 4) and (moves[i]["id"] in theft or moves[i] is back):
                mark(moves[i], "theft")
                i += 1
            continue
        following = moves[i + 1] if i + 1 < len(moves) else None
        if (following and not dep(m) and not m["amount"] and not following["amount"]
                and not settled(m) and not settled(following) and following["frm"] == m["to"]
                and following["to"] == m["frm"] and ZERO not in (m["frm"], m["to"])
                and following["id"] not in theft):
            flush()
            mark(m, "parked")
            mark(following, "parked")
            i += 2
            continue
        if dep(m):
            run.append(m)
        else:
            flush()
            mark(m, tone_of(m))
        i += 1
    flush()
    return tones


def fmt(x):
    s = f"{x:,.4f}".rstrip("0").rstrip(".")
    return s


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


def tone_of(move):
    kind = event(move)
    if kind == "Mint":
        return "mint"
    if kind == "Burn":
        return "burn"
    return "sale" if move["amount"] and move["price"] else "paid" if settled(move) else "xfer"


def wallet_lanes(r, who):
    funders = {}
    for cluster in r.get("clusters", []):
        for funding in cluster.get("funding", []):
            if funding.get("time") and funding["funder"] not in who:
                funders.setdefault(funding["funder"], f"F{len(funders) + 1}")
    sanctioned = {}
    for c in r["checks"]:
        if c["key"] == "seller":
            for t in c.get("tests", []):
                if t["group"] == "Sanctions match":
                    for a in t["ids"]:
                        sanctioned[a] = t["observed"]
    lanes = {}
    for a, l in who.items():
        lanes[a] = dict(label=l, addr=a, kind="mint" if a == ZERO else "wallet",
                        holder=a == r.get("holder"), ofac=sanctioned.get(a, ""))
    for a, l in funders.items():
        lanes[a] = dict(label=l, addr=a, kind="funder", holder=False, ofac=sanctioned.get(a, ""))
    for address in sanctioned.keys() & lanes.keys():
        entry = known.SDN.get(address.lower())
        if entry:
            lanes[address]["sdn"] = dict(
                name=entry["name"],
                id=entry["ent"],
                programs=[
                    f"{known.PROGRAMS[code]} ({code})" if code in known.PROGRAMS else code
                    for code in entry["programs"]
                ],
            )
    return lanes


def network(r, tone):
    """Transfers, funding links, and payments for the wallet figures."""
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
        pays, seen = {}, set()
        for m in r["movements"]:
            for x in m.get("related_payments") or []:
                f, t = x["frm"].lower(), x["to"].lower()
                if f not in mem or t not in mem or x.get("tx") in seen:
                    continue
                seen.add(x.get("tx"))
                g = pays.setdefault((f, t), dict(a=f, b=t, n=0, sums={}, first=None))
                g["n"] += 1
                amt, _, coin = x["price"].partition(" ")
                g["sums"][coin] = g["sums"].get(coin, 0) + float(amt.replace(",", ""))
                d = datetime.fromtimestamp(int(x["time"]), timezone.utc).strftime("%Y-%m-%d") if x.get("time") else ""
                g["first"] = min(filter(None, [g["first"], d])) if d else g["first"]
        funding = []
        for f in c.get("funding", []):
            if f["tx"] in seen:
                continue
            funding.append(dict(a=f["funder"], b=f["wallet"], eth=fmt(int(f["wei"]) / 1e18) + " ETH",
                                date=datetime.fromtimestamp(f["time"], timezone.utc).strftime("%Y-%m-%d") if f.get("time") else "", tx=f["tx"]))
            seen.add(f["tx"])
        # a payment that was also the wallet's first funding is shown once, as funding
        clusters.append(dict(
            members=c["wallets"],
            payments=[dict(a=g["a"], b=g["b"], n=g["n"], total=", ".join(f"{fmt(v)} {k}" for k, v in g["sums"].items()),
                           first=g["first"]) for g in pays.values()],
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
        connections=connections(r),
        escalation=r.get("escalation") or {},
        overall=overall,
        verdict=VERDICT[overall],
        headline=headline,
        tiles=[dict(key=s["key"], title=s["title"], ask=s["ask"], light=s["light"], word=s["word"]) for s in sections],
        sections=sections,
        lanes=wallet_lanes(r, who),
        network=network(r, transfer_tones(ms, set(theft))),
        stats=dict(transfers=len(ms), sales=len(sales), linked=sum(strong(m) for m in sales),
                   wallets=len([a for a in who if a != ZERO])),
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


def connections(r):
    """The links between wallets that held the NFT, the wallets in between, and
    the names wallets published, shaped for the figure."""
    inv = r.get("investigation") or {}
    if not inv.get("read"):
        return dict(links=[], names={}, via={})
    others = inv.get("others", {})
    links = [dict(a=x["a"], b=x["b"], kind=x["kind"], what=LINK[x["kind"]], n=x["n"],
                  via=x["via"], via_label=(others.get(x["via"], {}).get("label", "") if x["via"] else ""),
                  note=x.get("note", "")) for x in inv.get("links", [])]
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
