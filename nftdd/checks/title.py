from decimal import Decimal
from itertools import islice

from .. import chain
from ..events import BAZAAR, HOUSE
from ..models import short, utc


def onward(moves, i):
    """Stop at missing links, burns and subsequent mints."""
    for j in range(i + 1, len(moves)):
        x = moves[j]
        if x.frm != moves[j - 1].to or chain.ZERO in (x.frm, x.to):
            break
        yield x


def ago(seconds):
    m = seconds / 60
    return f"{m:,.0f} minutes" if m < 120 else f"{m / 60:,.0f} hours" if m < 48 * 60 else f"{m / 1440:,.0f} days"


def run(scan, r, c, nft):
    if nft is None or not all(
        type(nft.get(k)) is bool for k in ("is_disabled", "is_suspicious")
    ):
        c.gap("Marketplace restriction data incomplete.")
    if nft is not None and type(nft.get("is_disabled")) is bool:
        c.test("OpenSea stolen-item block", "yes, trading disabled" if nft["is_disabled"] else "no", "flag" if nft["is_disabled"] else "pass")
    else:
        c.test("OpenSea stolen-item block", "could not read", "na")
    if (nft or {}).get("is_disabled") is True:
        c.add(
            "OpenSea has blocked trading of this item, as it does for items reported stolen.",
            "Priority",
            certainty="Observed",
        )
    elif (nft or {}).get("is_suspicious") is True:
        c.add(
            "OpenSea marks this item as suspicious. The reason is not published.",
            "Review",
            certainty="Observed",
        )
    if r.standard != "ERC721" or not r.moves:
        c.gap("Unique custody path unavailable.")
        return
    if r.section("history").gaps:
        c.gap("Some custody or payment records remain unresolved.")
    hits = 0
    for i, m in enumerate(r.moves):
        if (
            m.kind
            not in (
                "Transfer",
                "Unresolved transfer",
                "Sale",
                "Package sale",
                "Zero consideration",
            )
            or not m.sender
            or m.frm == m.to
        ):
            continue
        following = islice(onward(r.moves, i), 5)
        resale = next(
            (
                x
                for x in following
                if x.tx != m.tx
                and x.sale
                and x.amount
                and 0 <= x.time - m.time <= 3 * 86400
            ),
            None,
        )
        small = False
        if m.sale:
            if resale and m.currency == resale.currency and m.amount:
                # Compare nominal fills against both the prior history and resale.
                history = [
                    Decimal(x.amount)
                    for x in r.moves[:i]
                    if x.amount and x.currency == m.currency and x.kind == "Sale"
                ]
                low = Decimal(m.amount) * 10 < Decimal(resale.amount)
                small = low and (
                    (history and Decimal(m.amount) * 10 < history[-1])
                    or (
                        m.currency in ("ETH", "WETH")
                        and Decimal(m.amount) < Decimal("0.01")
                    )
                )
                if low and not small:
                    m.context.append("Large upward resale jump. Check demand history.")
            if m.kind == "Package sale" and resale:
                to_holder = [
                    x
                    for x in m.legs
                    if x["role"] == "Order allocation" and x["to"] == m.frm
                ]
                small = not to_holder or all(
                    x["currency"] in ("ETH", "WETH")
                    and Decimal(x["amount"]) < Decimal("0.01")
                    for x in to_holder
                )
            if not small:
                continue
        if m.sender == m.frm and not small:
            continue
        if m.frm in (HOUSE, BAZAAR) or m.target == m.frm:
            m.context.append("Holder contract invoked. Verify custody instructions.")
            continue
        if not small and any(x["to"] == m.frm for x in m.legs):
            m.context.append(
                "Possible settlement to prior holder. Allocation unresolved."
            )
            continue
        role = scan.attempt(
            c,
            "Historical holder code" if not scan.offline else "Holder code",
            lambda: chain.role(
                scan, m.frm, "latest" if scan.offline else hex(m.block - 1)
            ),
            "Unknown",
        )
        m.role = role + (" · snapshot" if scan.offline else " · previous block")
        if role == "Contract" and not resale:
            m.context.append("Possible contract distribution. Authority unresolved.")
            continue
        extraction = m.sender == m.to and any(
            x.startswith("Multiple assets") for x in m.context
        )
        if not resale and m.kind != "Zero consideration" and not extraction:
            m.context.append(
                "Submitted by a different address. Authorization unresolved."
            )
            continue
        hits += 1
        later = next((x for x in onward(r.moves, i) if x.to == m.frm), None)
        g = m.id
        c.test("Signed by the holder", "no, by the recipient" if m.sender == m.to else f"no, by {m.sender}", "flag", [m.id], g)
        c.test("Holder received", "bundle, holder's share unclear" if m.package else f"only {m.price}" if small else "nothing", "flag", [m.id], g)
        c.test("Other assets taken in same transaction", "yes" if extraction else "no", "flag" if extraction else "info", [m.id], g)
        if role in ("No code", "Contract", "Delegated"):
            c.test("Holder was", {"No code": "an ordinary wallet", "Contract": "a contract", "Delegated": "a wallet with delegated code"}[role], "info", [], g)
        c.test("Resold within 3 days", f"yes, {ago(resale.time - m.time)} later for {resale.price}" if resale else "no", "flag" if resale else "info", [resale.id] if resale else [], g)
        c.test("Returned to the holder", f"yes, {ago(later.time - m.time)} later" if later and later.time - m.time < 7200 else f"yes, on {utc(later.time)[:10]}" if later else "no", "info", [later.id] if later else [], g)
        ids = [m.id]
        text = f"On {utc(m.time)[:10]} the NFT was taken from wallet {m.frm} " + (
            "inside a bundle"
            if m.package
            else f"for only {m.price}"
            if small
            else "without payment"
        )
        text += f", in a transaction {'the recipient' if m.sender == m.to else 'a third address'} sent"
        if extraction:
            text += " that also took other assets"
        if resale:
            ids.append(resale.id)
            text += f", and resold {ago(resale.time - m.time)} later for {resale.price}"
        text += ". This is the pattern of a phishing or drainer theft."
        if later:
            ids.append(later.id)
            text += " It later came back to the same wallet, which suggests a recovery."
        m.signals.append("Custody review")
        c.add(
            text,
            "Priority"
            if resale
            and role == "No code"
            and not m.package
            and m.kind != "Unresolved transfer"
            else "Review",
            ids,
            "Inferred",
            "Check authorization, settlement records, incident reports and any recovery agreement.",
        )
    c.scope = "Recipient, submitter, subsequent sales within three days and five movements, and observed returns. A valid signature cannot establish consent."
    if not hits:
        n = sum(1 for m in r.moves if m.frm != m.to and chain.ZERO not in (m.frm, m.to))
        c.test("Transfers tested", f"{n}, none unpaid and quickly resold", "pass")
        c.add(
            "A theft with a stolen private key looks like an ordinary transfer, so it would not show here."
        )
