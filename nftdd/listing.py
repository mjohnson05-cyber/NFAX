"""Optional public order comparison. Never constructs a transaction."""

import time
from decimal import Decimal

from .data import DataError
from .events import COINS, amount
from .inputs import address
from .known import MARKETPLACES
from .models import fmt, short, utc


def check_listing(scan, r, c):
    if not r.collection or scan.offline:
        return
    order = scan.os(f"/listings/collection/{r.collection}/nfts/{r.token_id}/best")
    if not order:
        c.gap("No best listing returned for this item.")
        return
    params = order["protocol_data"]["parameters"]
    off = params["offer"]
    if (
        order.get("chain") != "ethereum"
        or len(off) != 1
        or off[0]["token"].lower() != r.contract
        or int(off[0]["identifierOrCriteria"]) != r.token_id
        or int(off[0]["itemType"]) not in (2, 3)
    ):
        raise DataError("Listing does not uniquely identify this asset")
    maker = address(params["offerer"])
    if "Seaport" not in MARKETPLACES.get(order["protocol_address"].lower(), ""):
        raise DataError("Unrecognized listing protocol")
    expires = int(params["endTime"])
    qty = int(order["remaining_quantity"])
    if (
        order["status"] != "ACTIVE"
        or not int(params["startTime"]) <= time.time() < expires
        or qty <= 0
    ):
        c.gap("Returned order is inactive or outside its time window.")
        return
    payments = params["consideration"]
    recipients = sorted({address(x["recipient"]) for x in payments})
    r.offer.update(
        maker=maker,
        order=order.get("order_hash"),
        remaining=str(qty),
        expires=utc(expires),
        recipients=recipients,
    )
    c.add(
        f"OpenSea best listing · {short(maker)} · {qty} remaining · expires {utc(expires)}.",
        evidence=[maker],
    )
    if r.offer.get("seller") and maker != r.offer["seller"]:
        c.add(
            "The supplied seller differs from the best public listing. It may be a different offer.",
            "Review",
            [maker, r.offer["seller"]],
        )
    if r.owner and maker != r.owner:
        c.add(
            "Best listing maker differs from the current holder. Verify authority.",
            "Review",
            [maker, r.owner],
        )
    coins = {x["token"].lower() for x in payments}
    if (
        len(coins) != 1
        or not coins <= COINS.keys()
        or any(
            int(x["itemType"]) > 1 or x["startAmount"] != x["endAmount"]
            for x in payments
        )
    ):
        c.gap("Variable or mixed listing terms need manual review.")
        return
    v, s = amount(sum(int(x["startAmount"]) for x in payments), coins.pop())
    if int(off[0]["startAmount"]) != 1 or qty != 1:
        c.gap("Multi-unit order. Check remaining quantity and total consideration.")
        return
    r.offer["listing_price"] = f"{fmt(v)} {s}"
    c.add(
        "Recorded order total · "
        + r.offer["listing_price"]
        + ". Fulfillment and signature not tested.",
        evidence=recipients,
    )
    if r.offer.get("ask"):
        n, coin = r.offer["ask"].split()
        if coin.upper() != s.upper() or Decimal(n) != Decimal(v):
            c.add(
                "Supplied asking amount differs from the recorded best listing.",
                "Review",
            )
