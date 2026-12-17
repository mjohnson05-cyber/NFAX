"""Group the wallets that traded this NFT by where their money came from.

Investigators link Ethereum wallets mainly through funding: a new wallet can do
nothing until someone sends it ETH for fees, so one wallet bankrolling several
trading wallets is strong evidence they are run together (Victor, "Address
Clustering Heuristics for Ethereum", FC 2020). This module applies three links:

  funded    one trading wallet sent another its first ETH
  shared    two trading wallets got their first ETH from the same wallet
  payment   money moved directly between a buyer and seller outside the sale
            (found by wallets.deepen)

Exchanges and other services fund thousands of unrelated people, so a funder
counts only if it is an ordinary wallet that is not on the service list and has
sent fewer than SERVICE_NONCE transactions. Contracts are never counted as
funders. A link says the wallets are connected; it never says who owns them.
"""

from . import chain
from .known import MARKETPLACES
from .models import short
from .wallets import profile

SERVICE_NONCE = 2000

# Large exchange hot and cold wallets (public Etherscan labels). Used only to
# avoid false links. A missing entry is still caught by the nonce rule.
SERVICES = {
    "0x3f5ce5fbfe3e9af3971dd833d26ba9b5c936f0be": "Binance",
    "0xd551234ae421e3bcba99a0da6d736074f22192ff": "Binance",
    "0x564286362092d8e7936f0549571a803b203aaced": "Binance",
    "0xbe0eb53f46cd790cd13851d5eff43d12404d33e8": "Binance",
    "0xf977814e90da44bfa03b6295a0616a897441acec": "Binance",
    "0x28c6c06298d514db089934071355e5743bf21d60": "Binance",
    "0x21a31ee1afc51d94c2efccaa2092ad1028285549": "Binance",
    "0xdfd5293d8e347dfe59e90efd55b2956a1343963d": "Binance",
    "0x71660c4005ba85c37ccec55d0c4493e66fe775d3": "Coinbase",
    "0x503828976d22510aad0201ac7ec88293211d23da": "Coinbase",
    "0xddfabcdc4d8ffc6d5beaf154f18b778f892a0740": "Coinbase",
    "0x3cd751e6b0078be393132286c442345e5dc49699": "Coinbase",
    "0xb5d85cbf7cb3ee0d56b3bb207d5fc4b82f43f511": "Coinbase",
    "0xeb2629a2734e272bcc07bda959863f316f4bd4cf": "Coinbase",
    "0xa9d1e08c7793af67e9d92fe308d5697fb81d3e43": "Coinbase",
    "0x2910543af39aba0cd09dbb2d50200b3e800a63d2": "Kraken",
    "0x267be1c1d684f78cb4f6a176c4911b741e4ffdc0": "Kraken",
    "0x5f65f7b609678448494de4c87521cdf6cef1e932": "Gemini",
    "0x2faf487a4414fe77e2327f0bf4ae2a264a776ad2": "FTX",
    "0x6cc5f688a315f3dc28a7781717a9a798a59fda7b": "OKX",
    "0x6262998ced04146fa42253a5c0af90ca02dfd2a3": "Crypto.com",
}


class Groups:
    def __init__(self):
        self.parent = {}

    def find(self, a):
        self.parent.setdefault(a, a)
        while self.parent[a] != a:
            self.parent[a] = self.parent[self.parent[a]]
            a = self.parent[a]
        return a

    def join(self, a, b):
        self.parent[self.find(a)] = self.find(b)


def service(scan, check, f, cache):
    """Return a label if f should not count as a private funder, else ''."""
    if f in cache:
        return cache[f]
    label = SERVICES.get(f) or MARKETPLACES.get(f) or ""
    if not label:
        kind = scan.attempt(check, "Funder type", lambda: chain.role(scan, f))
        if kind == "Contract":
            label = "Contract"
        elif kind is None:
            label = "Unknown"
        else:
            n = scan.attempt(
                check,
                "Funder activity",
                lambda: chain.num(
                    scan.es(
                        module="proxy",
                        action="eth_getTransactionCount",
                        address=f,
                        tag="latest",
                    )
                ),
            )
            if n is None:
                label = "Unknown"
            elif n >= SERVICE_NONCE:
                label = f"High-volume wallet ({n:,} transactions)"
    cache[f] = label
    return label


def build(scan, r, check):
    """Set r.clusters and tag sales between linked wallets. Returns the sales checked."""
    sales = [m for m in r.sales if m.frm not in (chain.ZERO, m.to)]
    wallets = list(
        dict.fromkeys(a for m in reversed(sales) for a in (m.to, m.frm))
    )
    cap = len(wallets) if scan.deep or scan.offline else 10
    targets = wallets[:cap]
    funders = {}
    fundinfo = {}  # (funder, wallet) -> when and how much: for the figure only
    for a in targets:
        p = scan.attempt(
            check, "Funding history", lambda: profile(scan, a), essential=True
        )
        if not p:
            continue
        first = p["incoming"][0] if p["incoming"] else None
        rows = [x for x in (first, p["material"]) if x]
        funders[a] = {x["from"].lower(): x.get("hash", "") for x in rows}
        for x in rows:
            fundinfo[(x["from"].lower(), a)] = dict(
                tx=x.get("hash", ""), time=int(x.get("timeStamp") or 0), wei=str(x.get("value") or "0")
            )
    links = []
    g = Groups()
    by_funder = {}
    for a, fs in funders.items():
        for f, tx in fs.items():
            by_funder.setdefault(f, []).append((a, tx))
    services = {}
    excluded = {}
    for f, rows in by_funder.items():
        targets_funded = [a for a, _ in rows if a != f]
        if f in funders:
            # One trading wallet funded another: a direct link, no service test.
            for a, tx in rows:
                if a != f:
                    links.append(dict(a=f, b=a, reason="funded", via=f, tx=tx))
                    g.join(f, a)
            continue
        if len(set(targets_funded)) < 2:
            continue
        label = service(scan, check, f, services)
        if label:
            excluded[f] = label
            continue
        first, *rest = rows
        for a, tx in rest:
            if a != first[0]:
                links.append(dict(a=first[0], b=a, reason="shared", via=f, tx=tx))
                g.join(first[0], a)
    funding = []
    for x in links:
        if x["reason"] in ("funded", "shared"):
            for w in ((x["b"],) if x["reason"] == "funded" else (x["a"], x["b"])):
                info = fundinfo.get((x["via"], w))
                if info and not any(f["funder"] == x["via"] and f["wallet"] == w for f in funding):
                    funding.append(dict(funder=x["via"], wallet=w, shared=x["reason"] == "shared", **info))
    for m in sales:
        for x in m.related_payments:
            links.append(
                dict(a=m.frm, b=m.to, reason="payment", via="", tx=x.get("tx", ""))
            )
            g.join(m.frm, m.to)
    members = {}
    for a in g.parent:
        members.setdefault(g.find(a), []).append(a)
    clusters = []
    for root, ws in members.items():
        if len(ws) < 2:
            continue
        ws = sorted(ws, key=wallets.index if all(w in wallets for w in ws) else str)
        clusters.append(
            dict(
                wallets=ws,
                links=[x for x in links if g.find(x["a"]) == root],
                funding=[f for f in funding if f["wallet"] in g.parent and g.find(f["wallet"]) == root],
            )
        )
    r.clusters = clusters
    linked = 0
    for m in sales:
        if m.frm in g.parent and m.to in g.parent and g.find(m.frm) == g.find(m.to):
            linked += 1
            if "Linked wallets" not in m.signals:
                m.signals.append("Linked wallets")
    checked = sum(1 for a in targets if a in funders)
    check.scope = (
        f"Funding sources read for {checked} of {len(wallets)} trading wallets"
        f" (first ETH received, and first receipt of at least 0.01 ETH)."
        f" Exchanges, contracts and wallets with {SERVICE_NONCE:,}+ transactions are not counted as links."
    )
    if excluded:
        check.add(
            "Not counted as links, because they look like services: "
            + ", ".join(f"{short(f)} ({str(v)[:1].lower() + str(v)[1:].replace(' (', ', ').rstrip(')')})" for f, v in list(excluded.items())[:6])
            + ".",
            evidence=list(excluded)[:6],
        )
    if len(targets) < len(wallets):
        check.gap(
            f"{len(wallets) - len(targets)} older trading wallets not funding-checked."
        )
    return linked
