"""Decode trusted settlement events. A transaction total is never an item price."""

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, localcontext

from .chain import BATCH, SINGLE, TRANSFER_TOPIC, ZERO, addr, num, unpack
from .data import DataError
from .known import MARKETPLACES
from .models import fmt

WETH = "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2"
POOL = "0x0000000000a39bb272e79075ade125fd351887ac"
COINS = {
    ZERO: ("ETH", 18),
    WETH: ("WETH", 18),
    POOL: ("Blur Pool", 18),
    "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48": ("USDC", 6),
    "0xdac17f958d2ee523a2206206994597c13d831ec7": ("USDT", 6),
    "0x4d224452801aced8b2f0aebe155379bb5d594381": ("APE", 18),
    "0x6b175474e89094c44da98b954eedeac495271d0f": ("DAI", 18),
}
NOUNS = "0x9c8ff314c9bc7f6e59a9d9225fb22946427edc03"
HOUSE = "0x830bd73e4184cef73443c15111a1df14e495c706"
BAZAAR = "0x6d7c44773c52d396f43c2d511b81aa168e9a7a42"
LENDERS = {
    "0x29469395eaf6f95920e59f858042f0e28d98a20b": "Blend",
    "0xf896527c49b44aab3cf22ae356fa3af8e331f280": "NFTfi",
}
GONDI = "0xf46a58cada29ff34cf62f72357d2b37815506feb"
SEAPORT = "0x9d9af8e38d66c62e2c12f0225249fd9d721c54b83f48d9352c97c6cacdcb6f31"
WYVERN = "0xc4109843e0b7d514e4c093114b863f8e7d8d9a458c372cd51bfe526b588006c9"
LOOKS = {
    "0x95fb6205e23ff6bda16a2d1dba56b9ad7c783f67c96fa149785052f47696f2be",
    "0x68cd251d4d267c6e2034ff0088b990352b97b2002c0476587d0c4da889c11330",
}
BLUR2 = {
    "0x0fcf17fac114131b10f37b183c6a60f905911e52802caeeb3e6ea210398b81ab",
    "0x1d5e12b51dee5e4d34434576c3fb99714a85f57b0fd546ada4b0bddd736d12b2",
    "0x7dc5c0699ac8dd5250cbe368a2fc3b4a2daadb120ad07f6cccea29f83482686e",
}


def amount(raw, coin):
    symbol, places = COINS.get(coin, (f"base units of {coin}", 0))
    with localcontext() as ctx:
        ctx.prec = 110
        return format(Decimal(raw).scaleb(-places), "f"), symbol


def leg(a, b, c, n, i, role):
    v, s = amount(n, c)
    return dict(
        frm=a, to=b, token=c, units=str(n), amount=v, currency=s, index=i, role=role
    )


@dataclass
class Order:
    venue: str
    ref: str
    items: list
    payments: dict
    sender: str = ""
    recipient: str = ""
    kind: str = "Sale"
    legs: list = field(default_factory=list)


def seaport(l, venue):
    h, recipient, offer, consider = unpack(
        [
            "bytes32",
            "address",
            "(uint8,address,uint256,uint256)[]",
            "(uint8,address,uint256,uint256,address)[]",
        ],
        l["data"],
    )
    maker = addr(l["topics"][1])
    nft = lambda side: [(x[1], x[2], x[3]) for x in side if x[0] in (2, 3, 4, 5)]
    asks, bids = nft(offer), nft(consider)
    if not (asks or bids) or (asks and bids and asks != bids):
        return
    payments = defaultdict(int)
    for typ, c, _, v, *_rest in consider if asks else offer:
        if typ < 2:
            payments[c] += v
    if not payments:
        return
    legs = [
        leg("", dest, c, v, num(l["logIndex"]), "Order allocation")
        for typ, c, _, v, dest in consider
        if typ < 2
    ]
    return Order(
        venue,
        "0x" + h.hex(),
        asks or bids,
        dict(payments),
        maker if asks else "",
        recipient if asks and recipient != ZERO else ("" if asks else maker),
        legs=legs,
    )


def decode_order(l, assets, tx, coins):
    a = l["address"].lower()
    t = l.get("topics") or []
    if not t or a not in MARKETPLACES and a not in (HOUSE, BAZAAR):
        return
    venue = MARKETPLACES.get(a, "Auction")
    sig = t[0]
    if sig == SEAPORT and "Seaport" in venue:
        return seaport(l, venue)
    s = l["data"][2:]
    if len(s) % 64:
        return
    w = [int(s[i : i + 64], 16) for i in range(0, len(s), 64)]

    def address(i):
        return "0x" + f"{w[i]:064x}"[-40:]

    ref = "log " + str(num(l["logIndex"]))
    if sig == WYVERN and "Wyvern" in venue and len(w) == 3 and len(assets) == 1:
        c, i, b, d = assets[0]
        if not {addr(t[1]), addr(t[2])}.intersection((b, d)):
            return
        coin = ZERO if num(tx.get("value")) else WETH if WETH in coins else None
        if coin is not None:
            return Order(venue, ref, [(c, i, 1)], {coin: w[2]})
    if sig in LOOKS and venue == "LooksRare (v1)" and len(w) == 7:
        return Order(
            venue, "0x" + s[:64], [(address(3), w[4], w[5])], {address(2): w[6]}
        )
    if venue == "LooksRare (v2)" and sig in (
        "0x9aaa45d6db2ef74ead0751ea9113263d1dec1b50cea05f0ca2002cb8063564a4",
        "0x3ee3de4684413690dee6fff1a0a4f92916a1b97d1c5a83cdf24671844306b2e3",
    ):
        p, q = w[8] // 32, w[9] // 32
        if 0 < w[p] == w[q] <= len(w):
            return Order(
                venue,
                ref,
                [(address(7), w[p + 1 + j], w[q + 1 + j]) for j in range(w[p])],
                {address(6): sum(w[12:15])},
            )
    if (
        venue == "Blur"
        and sig == "0x61cbb2a3dee0b6064c2e681aadd61677fb4ef319f0b547508d495626f5a62f64"
    ):
        p = w[0] // 32
        return Order(
            venue,
            ref,
            [(address(p + 3), w[p + 4], w[p + 5])],
            {address(p + 6): w[p + 7]},
        )
    if venue == "Blur (v2)" and sig in BLUR2:
        coin = POOL if POOL in coins else ZERO if num(tx.get("value")) else None
        if coin is not None:
            return Order(
                venue,
                ref,
                [(address(2), w[1] >> 168, 1)],
                {coin: (w[2] >> 160) & ((1 << 88) - 1)},
            )
    if (
        venue == "X2Y2"
        and sig == "0x3cbb63f144840e5b1b0a38a7c19211d2e89de4d7c5faf8b2d3c1776c302d1d33"
        and len(w) >= 23
        and w[16] == 1
        and w[12] == w[22]
    ):
        return Order(venue, t[1], [(address(17), w[18], 1)], {address(7): w[12]})
    if (
        a == HOUSE
        and sig == "0xc9f72b276a388619c6d185d146697036241880c36654b1a3ffdad07c24038d99"
    ):
        return Order(
            "Nouns auction",
            ref,
            [(NOUNS, num(t[1]), 1)],
            {ZERO: w[1]},
            HOUSE,
            address(0),
            "Auction",
        )
    if (
        a == BAZAAR
        and sig == "0xef4e2262a841641690bb931801dc0d1923e6b417cd217f91f8049d8aa9f5f086"
    ):
        return Order(
            "SuperRare auction",
            ref,
            [(addr(t[1]), num(t[3]), 1)],
            {address(1): w[2]},
            BAZAAR,
            addr(t[2]),
            "Auction",
        )


def reconstruct(c, tid, moves, tx, receipt, internal=()):
    """Attach each order to one matching delivery. Preserve unallocated and conflicting evidence."""
    if (
        not isinstance(receipt.get("logs"), list)
        or num(receipt.get("status", "0x1")) != 1
    ):
        raise DataError("Unusable receipt")
    logs = receipt["logs"]
    assets = []
    legs = []
    coins = set()
    orders = []
    sender = (tx.get("from") or "").lower()
    target = (tx.get("to") or "").lower()
    if num(tx.get("value")):
        legs.append(
            leg(sender, target, ZERO, num(tx["value"]), -1, "Transaction value")
        )
    for j, x in enumerate(internal):
        if x.get("isError", "0") == "0" and int(x.get("value") or 0):
            legs.append(
                leg(
                    x["from"].lower(),
                    x["to"].lower(),
                    ZERO,
                    int(x["value"]),
                    j,
                    "Internal ETH",
                )
            )
    for l in logs:
        t = l.get("topics") or []
        if not t:
            continue
        token = l["address"].lower()
        if t[0] == TRANSFER_TOPIC and len(t) == 4:
            assets.append((token, num(t[3]), addr(t[1]), addr(t[2])))
        if t[0] in (SINGLE, BATCH):
            assets.append((token, None, addr(t[2]), addr(t[3])))
        if t[0] == TRANSFER_TOPIC and len(t) == 3 and len(l.get("data", "")) == 66:
            f, d = addr(t[1]), addr(t[2])
            if f != d and num(l["data"]):
                legs.append(
                    leg(
                        f,
                        d,
                        token,
                        num(l["data"]),
                        num(l["logIndex"]),
                        "Token movement",
                    )
                )
                coins.add(token)
    # Wyvern emits its match after delivery, without an item ID. Partition
    # by match boundaries. Do not assign a cart total to individual items.
    pending = []
    for l in logs:
        topics = l.get("topics") or []
        if topics and topics[0] == TRANSFER_TOPIC and len(topics) == 4:
            pending.append(
                (l["address"].lower(), num(topics[3]), addr(topics[1]), addr(topics[2]))
            )
        if topics and topics[0] in (SINGLE, BATCH):
            pending.append(None)
        if (
            topics
            and topics[0] == WYVERN
            and "Wyvern" in MARKETPLACES.get(l["address"].lower(), "")
        ):
            group, pending = pending, []
            if not group or None in group or len({x[2:] for x in group}) != 1:
                continue
            order = decode_order(l, group[:1], tx, coins)
            if order:
                order.items = [(x[0], x[1], 1) for x in group]
        else:
            order = decode_order(l, assets, tx, coins)
        if order and (c, tid) in [(a, i) for a, i, _ in order.items]:
            orders.append(order)
    pairs = defaultdict(list)
    for o in orders:
        eligible = [
            m
            for m in moves
            if any((a, i, n) == (c, tid, int(m.quantity)) for a, i, n in o.items)
            and (not o.sender or m.frm == o.sender)
            and (not o.recipient or m.to == o.recipient)
        ]
        if len(eligible) == 1:
            pairs[eligible[0].id].append(o)
    for m in moves:
        m.sender, m.target = sender, target
        m.legs = legs.copy()
        m.venue = MARKETPLACES.get(target, "")
        matches = pairs[m.id]
        if len(matches) == 2:
            # Match a sell order to its funding order only if the bid-side fees
            # reconcile exactly. Retain both references and only one gross price.
            ask, bid = sorted(matches, key=lambda x: bool(x.sender), reverse=True)
            residual = bid.payments.copy()
            for x in bid.legs:
                residual[x["token"]] = residual.get(x["token"], 0) - int(x["units"])
            if (
                ask.sender == m.frm
                and not bid.sender
                and bid.recipient == m.to
                and ask.items == bid.items
                and residual == ask.payments
            ):
                matches = [ask]
                m.notes.append(
                    "Matched bid " + bid.ref + " reconciled after separate fees."
                )
                m.legs.extend(bid.legs)
        if len(matches) == 1:
            o = matches[0]
            m.venue = o.venue
            m.order = o.ref
            m.legs.extend(o.legs)
            m.basis = "Settlement event · " + o.venue
            if len(o.items) > 1 or len(o.payments) > 1:
                m.kind = "Package sale"
                m.package = (
                    " + ".join(
                        f"{fmt(v)} {s}"
                        for v, s in (amount(n, a) for a, n in o.payments.items())
                    )
                    + " total"
                )
                m.notes.append(
                    "Shared consideration. No independent item price assigned."
                )
            else:
                coin, n = next(iter(o.payments.items()))
                m.amount, m.currency = amount(n, coin)
                m.kind = (
                    "Paid mint"
                    if m.frm == ZERO
                    else "Financed sale"
                    if target == GONDI
                    else o.kind
                )
                if not n:
                    m.kind = "Zero consideration"
                if m.currency.startswith("base units"):
                    m.notes.append("Token precision unresolved.")
                if o.venue == "LooksRare (v1)" and num(tx.get("value")):
                    m.notes.append(
                        "Order denominated in WETH. ETH entered the exchange."
                    )
            continue
        if m.kind in ("Mint", "Burn", "Sink transfer"):
            continue
        if sum(f == m.frm and d == m.to for _, _, f, d in assets) > 1:
            m.context.append("Multiple assets moved together between these addresses.")

        if orders:
            if len(moves) > 1 and pairs and not matches:
                m.kind = "Intermediate hop"
            else:
                m.notes.append("Order and delivery could not be matched uniquely.")
            continue
        if target in LENDERS or m.frm in LENDERS or m.to in LENDERS:
            m.venue = next(LENDERS[x] for x in (target, m.frm, m.to) if x in LENDERS)
            m.kind = "Lending activity"
            for log in logs:
                if log.get("address", "").lower() not in LENDERS:
                    continue
                topics = log.get("topics") or []
                if (
                    topics
                    and topics[0]
                    == "0x3687d64f40b11dd1c102a76882ac1735891c546a96ae27935eb5c7865b9d86fa"
                    and len(topics) == 4
                    and m.to == addr(topics[2])
                ):
                    m.kind = "Collateral return"
                    m.basis = f"NFTfi repayment · loan {num(topics[1])}"
                if topics and topics[0] in (
                    "0x2469cc9e12e74c63438d5b1117b318cd3a4cdaf9d659d9eac6d975d14d963254",
                    "0xb71caf41fe0e019dbe21a1ae3493f11a729c31548ed1e304ae7f6e8c8df275de",
                ):
                    loan, asset = unpack(["uint256", "address"], log["data"])
                    if asset == c and m.frm == log["address"].lower():
                        m.kind = (
                            "Collateral return"
                            if topics[0].startswith("0x2469")
                            else "Collateral seizure"
                        )
                        m.basis = f"Blend · loan {loan}"
            m.notes.append("Loan terms require position records.")
        elif (
            (
                target == HOUSE
                or m.to == HOUSE
                or any(l.get("address", "").lower() == HOUSE for l in logs)
            )
            and c == NOUNS
            and (m.to == HOUSE or any(x.frm == ZERO for x in moves))
        ):
            m.kind = "Auction deposit" if m.to == HOUSE else "Distribution"
        elif m.target == m.frm and (tx.get("input") or "").startswith("0x6a761202"):
            m.kind = "Wallet execution"
            m.role = "Safe execution path"
        elif target in (
            "0x5ff137d4b0fdcd49dca30c7cf57e578a026d2789",
            "0x0000000071727de22e5e9d8baf0edac6f37da032",
        ):
            m.kind = "Relayed transfer"
        elif legs:
            m.kind = "Unresolved transfer"
            m.notes.append(
                "Value moved in this transaction. Its purpose or allocation is unresolved."
            )
        elif len(assets) > 1:
            m.notes.append("Several assets or custody steps in one transaction.")
