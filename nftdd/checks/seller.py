import time

from .. import chain, known
from ..models import short, utc
from ..wallets import account, profile
from ..cluster import SERVICES


def run(scan, r, c):
    from ..listing import check_listing

    scan.attempt(c, "Public listing", lambda: check_listing(scan, r, c))
    seller = r.offer.get("seller") or r.offer.get("maker")
    if not seller:
        c.gap("No seller address was supplied, so only the current holder was profiled.")
    if r.owner:
        c.add("Recorded holder · " + r.owner, evidence=[r.owner])
    if seller:
        if r.offer.get("seller"):
            c.add("Buyer-supplied seller · " + seller, evidence=[seller])
        if r.owner and seller != r.owner:
            c.add(
                "Seller differs from the recorded holder.",
                "Review",
                [seller, r.owner],
                "Observed",
                "Verify escrow, delegation or delivery authority.",
            )
        if r.standard == "ERC1155":
            n = scan.attempt(
                c,
                "Seller balance",
                lambda: chain.call(
                    scan,
                    r.contract,
                    "balanceOf(address,uint256)",
                    chain.word(seller) + chain.u256(r.token_id),
                    "uint256",
                ),
            )
            if n is not None:
                c.add(
                    f"Observed seller balance · {n} units.",
                    "Priority" if not n else "Context",
                )
    if r.offer.get("ask") and not r.offer.get("listing_price"):
        c.add(
            "Supplied asking price · "
            + r.offer["ask"]
            + ". Listing terms and validity have not been independently confirmed."
        )
    people = list(
        dict.fromkeys(
            a
            for a in (
                seller,
                r.owner,
                r.offer.get("maker"),
                *r.offer.get("recipients", []),
                *[m.to for m in reversed(r.moves)],
                *[m.frm for m in r.moves],
            )
            if a and a not in (chain.ZERO, chain.DEAD)
        )
    )
    current = {seller, r.owner, r.offer.get("maker"), *r.offer.get("recipients", [])}
    if not people:
        c.gap("No screenable address identified.")
        return
    targets = people if scan.deep or scan.offline else people[:40]
    answers = scan.parallel(
        c,
        lambda a: chain.sanctioned(scan, a),
        targets,
        "Sanctions oracle",
        essential=True,
    )
    checked = []
    missing = []
    for a, hit in zip(targets, answers):
        if hit is True:
            c.test(
                "Sanctioned address" + (" (current holder or seller)" if a in current else " (earlier holder)"),
                a + (" · " + known.sdn(a) if known.sdn(a) else " · entity not in the local SDN copy"),
                "flag", [a], group="Sanctions match",
            )
            c.add(
                f"Oracle match for {a} · "
                + (
                    "current or supplied address."
                    if a in current
                    else "historical participant."
                ),
                "Priority" if a in current else "Review",
                [a],
                "Observed",
                "Confirm identity and current status with an authoritative source.",
            )
        elif hit is False:
            checked.append(a)
        else:
            missing.append(a)
    if checked:
        c.add(
            f"{len(checked)} addresses returned no match in the recorded oracle response.",
            evidence=checked,
        )
    missing += people[len(targets) :]
    if missing:
        c.gap(f"{len(missing)} of {len(people)} observed addresses unscreened.")
        c.add("Unresolved address checks", evidence=missing, certainty="Unknown")
    hits = sum(h is True for h in answers)
    c.test(
        "Wallets screened",
        f"{len(people) - len(missing)} of {len(people)}",
        "info" if not missing else "na",
        group="OFAC sanctions list",
    )
    c.test(
        "On the sanctions list",
        f"{hits} wallet{'s' if hits != 1 else ''}" if hits else "none",
        "flag" if hits else "pass" if not missing else "na",
        group="OFAC sanctions list",
    )
    c.scope = f"{len(people) - len(missing)} of {len(people)} addresses in the history were screened against today's sanctions list."
    if r.section("history").gaps:
        c.gap("The list of earlier holders may be incomplete.")
    for a in (seller, r.owner):
        if a and any(
            a in (m.frm, m.to) and "Linked wallets" in m.signals
            or a in (m.frm, m.to) and m.signals and "Repeated pair" in m.signals
            for m in r.sales
        ):
            c.test("Traded with linked wallets", "yes, see Trading anomalies", "flag", [a], group="Seller" if a == seller and a != r.owner else "Current holder")
            c.add(
                f"{a} took part in the linked-wallet sales. See Trading anomalies.",
                "Review",
                [a],
                "Inferred",
            )
    for a in people:
        if a not in (seller, r.owner):
            continue
        who = "Seller" if a == seller and a != r.owner else "Current holder"
        role = scan.attempt(c, "Address type", lambda: chain.role(scan, a))
        if role:
            c.test("Kind of address", {"No code": "ordinary wallet", "Contract": "contract", "Delegated": "wallet with delegated code"}.get(role, role), "info", [a], group=who)
            c.add(f"{a} · {role} at observation time. Beneficial owner unknown.")
        p = scan.attempt(c, "Initial ETH history", lambda: profile(scan, a))
        if p and p["first"]:
            age = (time.time() - p["first"]) / 86400
            c.test("Wallet age", f"{age / 365:,.1f} years, since {utc(p['first'])[:10]}" if age >= 365 else f"{age:,.0f} days, since {utc(p['first'])[:10]}", "flag" if age < 7 else "pass", [a], group=who)
            c.add(
                f"{a} · first activity {utc(p['first'])[:10]}"
                + (
                    f", only {age:.0f} days ago. New wallets are common in scams."
                    if age < 7
                    else "."
                ),
                "Review" if age < 7 else "Context",
                [a],
            )
            funder = (p.get("material") or {}).get("from", "").lower()
            c.test(
                "First ETH from",
                (f"{known.MIXERS[funder]} (mixer)" if funder in known.MIXERS
                 else f"{known.CEX.get(funder) or SERVICES.get(funder)} (exchange)" if funder in known.CEX or funder in SERVICES
                 else f"private wallet {funder}") if funder else "not found",
                "flag" if funder in known.MIXERS else "pass" if funder else "na",
                [funder] if funder else [],
                group=who,
            )
            if funder in known.MIXERS:
                c.add(
                    f"{a} got its first significant ETH from {known.MIXERS[funder]}. A mixer as the funding source hides where the money came from.",
                    "Review",
                    [a, p["material"].get("hash", "")],
                )
        else:
            c.gap("Earliest account activity unknown.")
        recent = scan.attempt(
            c,
            "Recent ETH history",
            lambda: list(account(scan, a, "txlistinternal", sort="desc")),
            [],
        )
        for x in recent + (p or {}).get("incoming", []):
            if (
                x.get("from", "").lower() in known.MIXERS
                and x.get("to", "").lower() == a
                and int(x["value"]) > 0
            ):
                c.add(
                    f"{a} later received ETH from a Tornado Cash pool. Anyone can send this, so it is noted, not flagged.",
                    evidence=[x.get("hash", "")],
                )
                break
