"""When the first pass finds a risk indicator, the scan widens itself: every
wallet's funding is read and the link search from the research literature runs
on every holder (investigate.py). This module decides whether to widen and
folds what the wider search finds into the checks, so it can change a light.

Rules, fixed before any evaluation (archive/INTEGRATE_PLAN.md §2):
- Wash trading. A trade counts as between linked wallets when the first-pass
  signals say so, when buyer and seller sent ETH to each other directly or paid
  into the same exchange deposit address, or when it is an unpriced trade
  between a pair that traded three or more times. The existing red rule then
  applies: most trades linked, the latest priced sale linked, or an outside
  buyer right after linked trades. Unpriced trades count toward "most trades"
  but not toward "latest", which is about the last price a buyer can see
  (amended 2026-12-15 after Bored Ape #8398, a development case: a private
  165 ETH deal between connected wallets has no public price). A connection only through other wallets (a shared private funder,
  exit or intermediary, or a chain of links) can make the check yellow, never red.
- Counterparty screening. A funding trail that reaches a mixer: yellow. One
  that reaches a sanctioned address: red.
- Unauthorized transfer. The receiver-to-holder result is shown; the light
  does not change.
"""

from collections import Counter, defaultdict

from .chain import ZERO
from .investigate import settled
from .models import short

DIRECT = "Direct ETH between buyer and seller"
DEPOSIT = "Shared exchange deposit address"
UNPRICED = "Unpriced trade"
CHAINED = "Connected through other wallets"

LINK = {
    "direct": "direct ETH",
    "deposit": "same exchange deposit",
    "nft": "NFT passed unpaid",
    "path": "ETH relayed through a private wallet",
    "funder": "same private funder",
    "exit": "same private exit wallet",
    "standard": "shared funding source",
}


def unpriced_pairs(moves):
    """Wallet pairs with three or more paid transfers this report cannot price."""
    n = Counter(tuple(sorted((m.frm, m.to))) for m in moves if settled(m))
    return {k: v for k, v in n.items() if v >= 3}


def indicators(r):
    """Plain reasons to widen the search, from the first pass. Empty: stop there."""
    out = []
    w, t, s = r.section("wash"), r.section("title"), r.section("seller")
    sales = [m for m in r.sales if m.frm != ZERO]
    linked = [m for m in sales if any(x in m.signals for x in ("Linked wallets", "Earlier funding candidate", "Later reverse payment needs explanation",
                                                               "Earlier material ETH funding from counterparty", "Repeated pair", "Same-address settlement"))]
    if linked:
        out.append(f"{len(linked)} sale{'s' if len(linked) != 1 else ''} between linked wallets")
    shared = {x["via"] for c in r.clusters for x in c["links"] if x["reason"] == "shared" and x["via"]}
    funded = [x for c in r.clusters for x in c["links"] if x["reason"] == "funded"]
    if shared:
        out.append(f"{len(shared)} shared funding source{'s' if len(shared) != 1 else ''}")
    if funded:
        out.append(f"{len(funded)} wallet{'s' if len(funded) != 1 else ''} funded by another holder")
    trips = [m for m in sales if "Short ownership cycle" in m.signals]
    if trips and not linked:
        out.append(f"{len(trips)} sale{'s' if len(trips) != 1 else ''} back to an earlier holder")
    up = unpriced_pairs(r.moves)
    if up:
        n = sum(up.values())
        out.append(f"{n} paid transfers through a contract this report cannot price")
    if any(f["level"] in ("Priority", "Review") for f in t.findings):
        out.append("a transfer that matches the theft pattern")
    if s.light in ("red", "yellow"):
        out.append("a flag on the holder or seller")
    return out


def _pair(a, b):
    return tuple(sorted((a, b)))


def chain_text(ch):
    """Addresses stay full; the page replaces them with wallet letters."""
    if not ch:
        return ""
    parts = [ch[0]["a"]]
    for e in ch:
        parts.append(f"{e['b']} ({LINK.get(e['kind'], e['kind'])}{' ' + e['via'] if e.get('via') else ''})")
    return " → ".join(parts)


def apply_wash(r, w):
    """Add the wider search's evidence to the trades, then re-decide the light."""
    inv = r.investigation or {}
    if not inv.get("read"):
        return
    from .checks import wash

    by_pair = defaultdict(list)
    for x in inv["links"]:
        by_pair[_pair(x["a"], x["b"])].append(x)
    strong = {k: [x for x in v if x["strength"] == "strong"] for k, v in by_pair.items()}
    joined = set(inv.get("extended_linked", [])) | set(inv.get("unpriced_linked", []))
    up = unpriced_pairs(r.moves)
    for m in r.moves:
        trade = (m.sale and m.frm != ZERO and m.frm != m.to) or settled(m)
        if not trade:
            continue
        k = _pair(m.frm, m.to)
        if settled(m) and UNPRICED not in m.signals:
            m.signals.append(UNPRICED)
            if k in up and "Repeated pair" not in m.signals:
                m.signals.append("Repeated pair")
        kinds = {x["kind"] for x in strong.get(k, [])}
        if "direct" in kinds and DIRECT not in m.signals:
            m.signals.append(DIRECT)
        if "deposit" in kinds and DEPOSIT not in m.signals:
            m.signals.append(DEPOSIT)
        if m.id in joined and not wash.strong(m) and CHAINED not in m.signals:
            m.signals.append(CHAINED)
    wash.reverdict(r, w)

    # the evidence behind the verdict, as rows of the check's tables
    G = "How the holders are connected"
    for k, xs in sorted(by_pair.items(), key=lambda kv: (-any(x["strength"] == "strong" for x in kv[1]), -sum(x["n"] for x in kv[1])))[:40]:
        kinds = defaultdict(lambda: dict(n=0, via=[], note=""))
        for x in xs:
            g = kinds[x["kind"]]
            g["n"] += x["n"]
            g["note"] = g["note"] or x.get("note", "")
            if x["via"] and x["via"] not in g["via"]:
                g["via"].append(x["via"])
        parts = []
        for kind, g in kinds.items():
            t = LINK[kind]
            t = t[0].upper() + t[1:]
            if g["note"]:
                t += f" ({g['note']})"
            if len(g["via"]) == 1:
                t += f" {g['via'][0]}"
            elif len(g["via"]) > 1:
                t += f" ×{len(g['via'])} wallets"
            elif g["n"] > 1:
                t += f" ×{g['n']}"
            parts.append(t)
        text = " · ".join(parts)
        w.test(f"{k[0]} – {k[1]}", text, "flag" if any(x["strength"] == "strong" for x in xs) else "info",
               [t for x in xs for t in x["txs"][:1]], group=G)
    if inv.get("unpriced"):
        G2 = "Trades NFAX cannot price"
        rows = defaultdict(list)
        for x in inv["unpriced"]:
            rows[_pair(x["frm"], x["to"])].append(x)
        for k, xs in sorted(rows.items(), key=lambda kv: -len(kv[1]))[:12]:
            ln = [LINK[x["kind"]] + (f" ×{x['n']}" if x["n"] > 1 else "") for x in by_pair.get(k, []) if x["strength"] == "strong"]
            w.test(f"{k[0]} ⇄ {k[1]}",
                   f"{len(xs)} trade{'s' if len(xs) != 1 else ''}, {sum(x['eth'] for x in xs):,.2f} ETH, nearly all to the previous holder"
                   + (f" · also {', '.join(ln)}" if ln else ""),
                   "flag" if len(xs) >= 3 or ln else "info", [x["id"] for x in xs[:3]], group=G2)
    chains = inv.get("chains", {})
    ms = {m.id: m for m in r.moves}
    chained = [ms[i] for i in chains if i in ms and CHAINED in ms[i].signals]
    for m in chained[:12]:
        w.test(f"{m.frm} → {m.to}" + (f" · {m.price}" if m.amount else ""), chain_text(chains[m.id]), "flag", [m.id],
               group="Sales between indirectly connected wallets")
    if inv.get("merged"):
        w.add("The wider search joined groups of linked wallets that had looked separate.", evidence=[])
    # coverage, in one plain sentence
    w.scope = (w.scope + " " if w.scope else "") + (
        f"Full ETH history read for {inv['read']} of {inv['holders']} holders"
        + (f" ({len(inv['partial'])} very active {'one' if len(inv['partial']) == 1 else 'ones'} in part)" if inv.get("partial") else "") + "."
    )
    if inv.get("unread"):
        w.gap(f"{len(inv['unread'])} wallet histories unavailable.")


def apply_title(r, t):
    inv = r.investigation or {}
    if not inv.get("read"):
        return
    for x in inv.get("theft", []):
        t.test("Receiver connected to the holder",
               ("yes: " + chain_text(x["chain"]) + ". Possibly the holder's own wallet.") if x["chain"]
               else "no link in either wallet's ETH history",
               "info", [], group=x["id"])


def apply_seller(r, s):
    """Who the wallets are: names they published and where their money came from."""
    inv = r.investigation or {}
    if not inv.get("read"):
        return
    names, trails, others = inv.get("names", {}), inv.get("trails", {}), inv.get("others", {})
    linked = [a for g in inv.get("groups", []) for a in g]
    people = list(dict.fromkeys([a for a in [r.owner] + linked if a] + list(names)))[:16]
    G = "Who the wallets are"
    for a in people:
        n = names.get(a) or {}
        nm = n.get("ens") or n.get("name") or ""
        bits = []
        if nm:
            src = "ENS" if n.get("ens") and nm == n.get("ens") else "OpenSea"
            bits.append(f"“{nm}” on {src}")
            if n.get("socials"):
                bits.append(", ".join(n["socials"][:3]))
        else:
            bits.append("No public name")
        t = trails.get(a) or []
        if t:
            who = lambda h: h["addr"] if h["kind"] in ("private", "holder") else h["label"]
            end = t[-1]
            hops = (f"Funded by {who(t[0])}, {t[0]['eth']}" if len(t) == 1
                    else f"Funded via {' ← '.join(who(h) for h in t)}")
            tail = {"exchange": "an exchange",
                    "mixer": "a mixer",
                    "sanctioned": "a sanctioned address",
                    "holder": "also held this NFT",
                    "private": "trail continues"}.get(end["kind"], "")
            bits.append(hops + (f" ({tail})" if tail else ""))
            if end["kind"] == "mixer":
                s.add(f"{a}'s money traces back to {end['label']}, a mixer, which hides where it came from.", "Review", [a, end["tx"]], "Observed")
            if end["kind"] == "sanctioned":
                s.add(f"{a}'s money traces back to a sanctioned address ({end['label']}).",
                      "Priority" if a == r.owner else "Review", [a, end["tx"]], "Observed",
                      "Confirm with an authoritative source before any transaction.")
        bad = t and t[-1]["kind"] in ("mixer", "sanctioned")
        role = " (current holder)" if a == r.owner else ""
        s.test(f"{a}{role}", " · ".join(bits), "flag" if bad else "info", [a], group=G)
    ends = inv.get("ends", [])
    by = {}
    for e in ends:  # one row per exchange, however many of its addresses were used
        b = by.setdefault(e["label"], dict(kind=e["kind"], wallets=[]))
        b["wallets"] += [x for x in e["wallets"] if x not in b["wallets"]]
    for label, b in list(by.items())[:10]:
        s.test(label, ", ".join(b["wallets"]), "flag" if b["kind"] in ("mixer", "sanctioned") else "info",
               [], group="Exchanges more than one holder used")
    if ends:
        s.add("Exchanges keep identity records, so legal process served on them could identify these wallets' owners.")


def _day(t):
    from .models import utc

    return utc(t)[:10] if t else "date unknown"


def summary(reasons, widened, forced, inv):
    """One line for the top of the report: whether the search widened, and why."""
    if not widened:
        return dict(widened=False, reasons=[], text="Nothing in the first pass called for a wider search.")
    read = (f" Full ETH history read for {inv.get('read', 0)} of {inv.get('holders', 0)} holders"
            + (f" ({len(inv['partial'])} very active {'one' if len(inv['partial']) == 1 else 'ones'} in part)." if inv.get("partial") else ".")) if inv.get("holders") else ""
    if reasons:
        found = reasons[0] if len(reasons) == 1 else ", ".join(reasons[:-1]) + " and " + reasons[-1]
        why = f"Widened because the first pass found {found}."
    else:
        why = "Widened on request."
    return dict(widened=True, reasons=reasons, forced=forced, text=why + read)
