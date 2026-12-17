"""The wider link search used in the research literature.

The first pass links two wallets only through their first funding and through
payments between a buyer and seller around a sale. Published methods look wider:

  Tošić, Vičič & Hrovatin (2025), Financial Innovation 11:86: any path of plain
      ETH transfers between two holders, at any time, up to a few hops, with
      exchanges removed; a no-payment NFT transfer is also a link. A sale is a
      wash trade when buyer and seller fall in one cluster.
  La Morgia et al. (2023), ICDCS: a common funder (any funding before the first
      NFT move) and a common exit (one address paid by two or more of the wallets
      after the last NFT move).
  Victor (2020), Financial Cryptography: wallets that pay into the same exchange
      deposit address belong to one exchange account.

This module applies those tests to the wallets that held one NFT, using each
wallet's own transaction history (oldest and newest 1,000 plain ETH transactions).
It runs when the first pass finds a risk indicator (escalate.py), which also
folds its findings into the checks under rules fixed before evaluation.

A link says two wallets are connected. It never says who owns them.
"""

import re
from collections import defaultdict
from itertools import islice

from eth_hash.auto import keccak

from . import chain, cluster, known
from .data import DataError
from .models import fmt, short, utc
from .wallets import account, profile

ZERO = chain.ZERO
PAGE = 1000          # transactions read from each end of a wallet's history
MAX_HOLDERS = 60
MAX_PROBES = 40      # unknown counterparties tested for being a service
MAX_DEPOSITS = 12    # common exits tested for being an exchange deposit address
TRAIL_HOPS = 3
MAX_TRAILS = 12
MAX_NAMES = 16
REGISTRY = "0x00000000000c2e074ec69a0dfb2997ba6c7d2e1e"  # ENS registry

STRENGTH = {
    "direct": "strong",       # ETH sent between the two wallets
    "deposit": "strong",      # both paid into one exchange deposit address
    "nft": "medium",          # NFT handed over with no payment
    "path": "medium",         # A -> private wallet -> B
    "funder": "medium",       # one private wallet funded both before they held the NFT
    "exit": "medium",         # both paid one private wallet after they held it
}
NAME = {
    "direct": "ETH sent directly between them",
    "deposit": "paid into the same exchange deposit address",
    "nft": "NFT handed over with no payment",
    "path": "ETH passed through one private wallet",
    "funder": "funded by the same private wallet",
    "exit": "paid out to the same private wallet",
}


def namehash(name):
    node = b"\0" * 32
    for label in reversed([x for x in name.split(".") if x]):
        node = keccak(node + keccak(label.encode()))
    return node


def ens(run, a):
    """The wallet's ENS primary name, only if the name also resolves back to it."""
    node = namehash(a[2:] + ".addr.reverse").hex()
    res = chain.call(run, REGISTRY, "resolver(bytes32)", node, "address")
    if res == ZERO:
        return ""
    name = chain.call(run, res, "name(bytes32)", node, "string")
    if not name or len(name) > 100:
        return ""
    n2 = namehash(name).hex()
    r2 = chain.call(run, REGISTRY, "resolver(bytes32)", n2, "address")
    if r2 == ZERO:
        return ""
    back = chain.call(run, r2, "addr(bytes32)", n2, "address")
    return name if back == a else ""


def opensea(run, a):
    j = run.os("/accounts/" + a)
    if not isinstance(j, dict):
        return {}
    name = str(j.get("username") or "")[:60]
    # OpenSea fills unnamed accounts with the address or its first characters
    if not name or name.lower() == "unnamed" or re.fullmatch(r"(0x)?[0-9a-fA-F]{3,40}", name):
        name = ""
    bio = str(j.get("bio") or "")[:200].strip()
    # verification codes and placeholders some services ask users to paste in
    if len(bio) < 6 or re.fullmatch(r"[A-Za-z]+-[A-Za-z0-9]{4,12}|[0-9 ]+", bio):
        bio = ""
    socials = [
        f"{x.get('platform')}: {x.get('username')}"
        for x in (j.get("social_media_accounts") or [])
        if isinstance(x, dict) and x.get("username")
    ][:3]
    out = dict(
        name=name,
        bio=bio,
        website=str(j.get("website") or "")[:120],
        socials=socials,
    )
    out = {k: v for k, v in out.items() if v}
    if out and j.get("joined_date"):
        out["joined"] = str(j["joined_date"])[:10]
    return out


def ledger(run, a):
    """Plain ETH transactions with value, oldest and newest PAGE each.
    Returns (rows, partial)."""
    rows = {}
    old = list(islice(account(run, a, "txlist", offset=PAGE), PAGE))
    for x in old:
        rows[x.get("hash")] = x
    partial = False
    if len(old) >= PAGE:
        new = list(islice(account(run, a, "txlist", offset=PAGE, sort="desc"), PAGE))
        for x in new:
            rows[x.get("hash")] = x
        partial = len(new) >= PAGE
    out = []
    for x in rows.values():
        v = int(x.get("value") or 0)
        f, t = x.get("from", "").lower(), x.get("to", "").lower()
        if v <= 0 or not f or not t or f == t:
            continue
        out.append(dict(frm=f, to=t, wei=v, time=int(x.get("timeStamp") or 0), tx=x.get("hash", "").lower()))
    return sorted(out, key=lambda x: x["time"]), partial


class Kinds:
    """What an outside address is: exchange, marketplace, mixer, contract, busy
    service, or a private wallet. Only private wallets can link two holders."""

    def __init__(self, run, check):
        self.run, self.check, self.memo, self.probes, self.cap = run, check, {}, 0, MAX_PROBES

    def known(self, a):
        if a in known.CEX:
            return ("exchange", known.CEX[a])
        if a in cluster.SERVICES:
            return ("exchange", cluster.SERVICES[a])
        if a in known.MARKETPLACES:
            return ("marketplace", known.MARKETPLACES[a])
        if a in known.MIXERS:
            return ("mixer", known.MIXERS[a])
        if known.sdn(a):
            return ("sanctioned", known.sdn(a).split(" · ")[0])
        if a in (ZERO, chain.DEAD):
            return ("null", "zero address")
        return None

    def of(self, a, probe=True):
        if a in self.memo:
            return self.memo[a]
        k = self.known(a)
        if k is None and probe and self.probes < self.cap:
            self.probes += 1
            role = self.run.attempt(self.check, "Counterparty type", lambda: chain.role(self.run, a))
            if role == "Contract":
                k = ("contract", "contract")
            elif role in ("No code", "Delegated"):
                n = self.run.attempt(
                    self.check,
                    "Counterparty activity",
                    lambda: chain.num(self.run.es(module="proxy", action="eth_getTransactionCount", address=a, tag="latest")),
                )
                if n is not None and n >= cluster.SERVICE_NONCE:
                    k = ("busy", f"high-volume wallet ({n:,} transactions)")
                elif n is not None:
                    k = ("private", "private wallet")
        if k is None:
            return ("unknown", "not checked")
        self.memo[a] = k
        return k


def trail(run, check, kinds, start, holders):
    """Follow first funding back from start until it reaches a service, a
    holder, a mixer or a dead end. Each hop: (address, kind, label, tx, time, eth)."""
    out, a = [], start
    for _ in range(TRAIL_HOPS):
        p = run.attempt(check, "Funding trail", lambda: profile(run, a))
        if not p:
            break
        t = p.get("material") or (p["incoming"][0] if p.get("incoming") else None)
        if not t:
            break
        f = t["from"].lower()
        kind, label = ("holder", "held this NFT") if f in holders else kinds.of(f)
        out.append(dict(addr=f, kind=kind, label=label, tx=t.get("hash", ""), time=int(t.get("timeStamp") or 0),
                        eth=fmt(int(t.get("value") or 0) / 1e18) + " ETH"))
        if kind != "private":
            break
        a = f
    return out


class Union:
    def __init__(self):
        self.p = {}

    def find(self, a):
        self.p.setdefault(a, a)
        while self.p[a] != a:
            self.p[a] = self.p[self.p[a]]
            a = self.p[a]
        return a

    def join(self, a, b):
        self.p[self.find(a)] = self.find(b)


def settled(m):
    """ETH the NFT's receiver paid in the transaction, when most of it reached the
    NFT's sender in the same transaction: a trade through a contract NFAX cannot
    decode. 0 when the transfer was priced, unpaid, or the money went elsewhere.
    Takes a Move or its exported dict."""
    g = m.get if isinstance(m, dict) else lambda k: getattr(m, k)
    frm, to = g("frm"), g("to")
    if g("kind") != "Unresolved transfer" or g("amount") or frm == ZERO or frm == to:
        return 0
    eth = lambda l: l.get("currency") == "ETH" and l.get("amount")
    legs = g("legs") or []
    paid = sum(float(l["amount"]) for l in legs if eth(l) and l.get("frm") == to and l.get("role") == "Transaction value")
    got = sum(float(l["amount"]) for l in legs if eth(l) and l.get("to") == frm and l.get("frm") != frm)
    return paid if paid > 0 and got >= 0.8 * paid else 0


def run(scan, r, check):
    """Sets r.investigation. check collects gaps (the wash check: links are price evidence)."""
    moves = r.moves
    theft = {
        x
        for f in r.section("title").findings
        if f["level"] in ("Priority", "Review")
        for x in f["evidence"]
    }
    order = list(dict.fromkeys(a for m in moves for a in (m.frm, m.to) if a not in (ZERO, chain.DEAD)))
    kinds = Kinds(scan, check)
    holders = []
    for a in order:
        k = kinds.known(a)
        if k and k[0] in ("exchange", "marketplace"):
            continue
        holders.append(a)
    # most recent holders first if the history is longer than the cap
    if len(holders) > MAX_HOLDERS:
        holders = list(reversed(list(reversed(holders))[:MAX_HOLDERS]))
    H = set(holders)
    first = {}
    last = {}
    for m in moves:
        if m.to in H:
            first.setdefault(m.to, m.time)
            last[m.to] = m.time
        if m.frm in H:
            last[m.frm] = m.time
    say = getattr(scan, "say", lambda *x, **k: None)
    say(f"Reading the full ETH history of {len(holders)} wallets", "stage", holders=len(holders))
    books, partial, unread = {}, [], []
    for a in holders:
        got = scan.attempt(check, "Wallet history", lambda: ledger(scan, a))
        if got is None:
            unread.append(a)
            continue
        books[a], cut = got
        say(f"{short(a)}: {len(books[a]):,} ETH transfers read", "read", addr=a, read=len(books), holders=len(holders))
        if cut:
            partial.append(a)

    links = []

    def link(a, b, kind, via="", txs=(), note=""):
        if a == b or a not in H or b not in H:
            return
        key = tuple(sorted((a, b)))
        for x in links:
            if x["key"] == key and x["kind"] == kind and x["via"] == via:
                x["txs"] = list(dict.fromkeys(x["txs"] + list(txs)))[:6]
                x["n"] += 1
                return
        links.append(dict(key=key, a=a, b=b, kind=kind, strength=STRENGTH[kind], via=via, txs=list(txs)[:6], n=1, note=note))
        say(f"{short(a)} – {short(b)}: {NAME[kind]}" + (f" ({note})" if note else ""), "link", a=a, b=b, via=via,
            strong=STRENGTH[kind] == "strong", links=len(links))

    # 1. direct ETH between holders, and the counterparties each holder shares
    sent_to = defaultdict(dict)    # x -> {holder: [rows]} holder paid x
    got_from = defaultdict(dict)   # x -> {holder: [rows]} x paid holder
    for a, rows in books.items():
        for x in rows:
            if x["frm"] == a and x["to"] in H:
                link(a, x["to"], "direct", txs=[x["tx"]])
            elif x["to"] == a and x["frm"] in H:
                link(x["frm"], a, "direct", txs=[x["tx"]])
            elif x["frm"] == a:
                sent_to[x["to"]].setdefault(a, []).append(x)
            elif x["to"] == a:
                got_from[x["frm"]].setdefault(a, []).append(x)
    # 2. no-payment NFT handovers (theft-pattern transfers excluded)
    for m in moves:
        if not m.amount and not settled(m) and m.frm in H and m.to in H and m.id not in theft and m.tx not in theft:
            link(m.frm, m.to, "nft", txs=[m.tx])
    # 3. shared counterparties: test the ones touching two or more holders, most-shared first
    shared = sorted(
        set(x for x, d in sent_to.items() if len(d) >= 2) | set(x for x, d in got_from.items() if len(d) >= 2)
        | set(x for x in sent_to if x in got_from and set(sent_to[x]) ^ set(got_from[x])),
        key=lambda x: (-(len(sent_to.get(x, {})) + len(got_from.get(x, {}))), x),  # address breaks ties, so every run agrees
    )
    ends = {}  # services that two or more holders used: where trails end, not links
    deposits = 0
    for x in shared:
        kind, label = kinds.of(x)
        touched = set(sent_to.get(x, {})) | set(got_from.get(x, {}))
        if kind != "private":
            if kind in ("exchange", "mixer", "sanctioned") and len(touched) >= 2:
                ends[x] = dict(addr=x, kind=kind, label=label, wallets=sorted(touched, key=order.index))
            continue
        fund = [a for a, rows in got_from.get(x, {}).items() if any(t["time"] <= first.get(a, 0) for t in rows)]
        exit_ = [a for a, rows in sent_to.get(x, {}).items() if any(t["time"] >= last.get(a, 1 << 62) for t in rows)]
        for a in fund[1:]:
            link(fund[0], a, "funder", via=x, txs=[got_from[x][fund[0]][0]["tx"], got_from[x][a][0]["tx"]])
        payers = list(sent_to.get(x, {}))
        if len(payers) >= 2 and deposits < MAX_DEPOSITS:
            deposits += 1
            ex = deposit(scan, check, kinds, x)
            if ex:
                for a in payers[1:]:
                    link(payers[0], a, "deposit", via=x, txs=[sent_to[x][payers[0]][0]["tx"], sent_to[x][a][0]["tx"]], note=ex)
                continue
        for a in exit_[1:]:
            link(exit_[0], a, "exit", via=x, txs=[sent_to[x][exit_[0]][-1]["tx"], sent_to[x][a][-1]["tx"]])
        for a in sent_to.get(x, {}):
            for b in got_from.get(x, {}):
                if a != b:
                    link(a, b, "path", via=x, txs=[sent_to[x][a][0]["tx"], got_from[x][b][0]["tx"]])
    # 4. clusters: standard links plus strong and medium extended links
    u = Union()
    for c in r.clusters:
        for w in c["wallets"][1:]:
            u.join(c["wallets"][0], w)
    for x in links:
        u.join(x["a"], x["b"])
    groups = defaultdict(list)
    for a in holders:
        groups[u.find(a)].append(a)
    groups = [g for g in groups.values() if len(g) >= 2]
    sales = [m for m in r.sales if m.frm != ZERO and m.frm != m.to]
    from .checks.wash import strong
    std = [m for m in sales if strong(m)]
    ext = [m for m in sales if strong(m) or (m.frm in u.p and m.to in u.p and u.find(m.frm) == u.find(m.to))]
    # trades paid in ETH through a contract NFAX cannot decode: kept apart from the
    # priced sales; linked when the two wallets are connected or traded 3+ times
    unpriced = [m for m in moves if settled(m)]
    pair = defaultdict(int)
    for m in unpriced + sales:
        pair[tuple(sorted((m.frm, m.to)))] += 1
    unpriced_linked = [m for m in unpriced if pair[tuple(sorted((m.frm, m.to)))] >= 3
                       or (m.frm in u.p and m.to in u.p and u.find(m.frm) == u.find(m.to))]
    # the shortest chain of links between each extended-linked sale's buyer and seller
    adj = defaultdict(list)
    for x in links:
        adj[x["a"]].append((x["b"], x))
        adj[x["b"]].append((x["a"], x))
    for c in r.clusters:
        for i, w in enumerate(c["wallets"]):
            for v in c["wallets"][i + 1:]:
                s = dict(a=w, b=v, kind="standard", strength="strong", via="", txs=[], n=1, note="")
                adj[w].append((v, s))
                adj[v].append((w, s))

    def chain_of(a, b):
        prev, todo = {a: None}, [a]
        while todo and b not in prev:
            nxt = []
            for x in todo:
                for y, e in adj[x]:
                    if y not in prev:
                        prev[y] = (x, e)
                        nxt.append(y)
            todo = nxt
        if b not in prev:
            return []
        out, y = [], b
        while prev[y]:
            x, e = prev[y]
            out.append(dict(a=x, b=y, kind=e["kind"], via=e["via"]))
            y = x
        return out[::-1]

    chains = {m.id: chain_of(m.frm, m.to) for m in ext + unpriced_linked}
    taken = []
    for m in moves:
        if m.id in theft and m.frm in H and m.to in H:
            taken.append(dict(id=m.id, frm=m.frm, to=m.to, chain=chain_of(m.frm, m.to)))
    # did the standard scan's separate groups turn out to be one?
    root_of = {}
    for i, c in enumerate(r.clusters):
        root_of.setdefault(u.find(c["wallets"][0]), []).append(i)
    merged = [ids for ids in root_of.values() if len(ids) > 1]
    # 5. funding trails for linked groups and the current holder
    kinds.cap = kinds.probes + 24  # trails get their own allowance
    starts = list(dict.fromkeys([a for g in groups for a in g] + [r.owner] if r.owner else [a for g in groups for a in g]))
    trails = {}
    for a in starts[:MAX_TRAILS]:
        t = trail(scan, check, kinds, a, H)
        if t:
            trails[a] = t
            if t[-1]["kind"] in ("exchange", "mixer", "sanctioned"):
                say(f"{short(a)}: money traces back to {t[-1]['label']}", "trail", addr=a, end=t[-1]["label"], bad=t[-1]["kind"] != "exchange")
    # 6. names the wallets published themselves
    people = list(dict.fromkeys(
        ([r.owner] if r.owner else [])
        + [a for g in groups for a in g]
        + [h["addr"] for t in trails.values() for h in t if h["kind"] == "private"]
        + [x["via"] for x in links if x["via"]]
    ))[:MAX_NAMES]
    names = {}
    for a in people:
        n = scan.attempt(check, "ENS name", lambda: ens(scan, a), "")
        p = scan.attempt(check, "OpenSea profile", lambda: opensea(scan, a), {}) or {}
        if n:
            p["ens"] = n
        if p:
            names[a] = p
            if p.get("ens") or p.get("name"):
                say(f"{short(a)} publishes the name {p.get('ens') or p.get('name')}", "name", addr=a)
    via = {}
    for x in links:
        if x["via"] and x["via"] not in via:
            via[x["via"]] = dict(addr=x["via"], kind=kinds.of(x["via"], probe=False)[0], label=kinds.of(x["via"], probe=False)[1])
    for t in trails.values():
        for h in t:
            via.setdefault(h["addr"], dict(addr=h["addr"], kind=h["kind"], label=h["label"]))
    for x in ends.values():
        via.setdefault(x["addr"], dict(addr=x["addr"], kind=x["kind"], label=x["label"]))
    r.investigation = dict(
        holders=len(holders),
        read=len(books),
        partial=partial,
        unread=unread,
        probes=kinds.probes,
        links=[{k: v for k, v in x.items() if k != "key"} for x in links],
        groups=[sorted(g, key=order.index) for g in groups],
        merged=merged,
        sales=len(sales),
        standard_linked=[m.id for m in std],
        extended_linked=[m.id for m in ext],
        unpriced=[dict(id=m.id, frm=m.frm, to=m.to, eth=round(settled(m), 4), time=m.time) for m in unpriced],
        unpriced_linked=[m.id for m in unpriced_linked],
        chains=chains,
        theft=taken,
        trails=trails,
        names=names,
        ends=list(ends.values()),
        others=via,
        scope=(
            f"Plain ETH history read for {len(books)} of {len(holders)} wallets that held the NFT "
            f"(oldest and newest {PAGE:,} transactions each{'; ' + str(len(partial)) + ' wallets have more and were read only in part' if partial else ''}). "
            f"Links up to two hops through private wallets; exchanges ({len(known.CEX):,} listed addresses), marketplaces, mixers, contracts "
            f"and wallets with {cluster.SERVICE_NONCE:,}+ transactions never count as links."
        ),
    )
    if unread:
        check.gap(f"Extended link search: {len(unread)} wallet histories unavailable.")


def deposit(scan, check, kinds, x):
    """Exchange name if x behaves like an exchange deposit address: an ordinary
    wallet that forwards what it receives to that exchange."""
    rows = scan.attempt(check, "Deposit test", lambda: list(islice(account(scan, x, "txlist", offset=100), 100)))
    if not rows:
        return ""
    out = [t.get("to", "").lower() for t in rows if t.get("from", "").lower() == x and int(t.get("value") or 0) > 0]
    if len(out) < 1:
        return ""
    names = [kinds.known(t) for t in out]
    ex = [k[1] for k in names if k and k[0] == "exchange"]
    if len(ex) * 10 >= len(out) * 8:  # at least 80 % of what it sends goes to one exchange
        top = max(set(ex), key=ex.count)
        if ex.count(top) * 10 >= len(out) * 8:
            return top
    return ""
