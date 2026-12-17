"""One acquisition context per report. No check can clear another check's gaps."""

import re
import time

import copy

from . import chain, escalate, history, investigate
from .checks import authenticity, contract, permanence, seller, title, wash
from .data import Run
from .inputs import address, parse_input as parse_input
from .models import Check, Report, utc


# Each Move field the wash check writes to: restored before the wider pass re-runs it.
MUTABLE = ("signals", "context", "notes", "related_payments", "checked")
WIDEN_SECONDS = 420   # the wider search's own time allowance
WIDEN_LOOKUPS = 1500  # and its own lookup allowance


def build(
    contract_address,
    token_id,
    progress=lambda *_: None,
    *,
    offline=False,
    archive=None,
    deep=False,
    offer=None,
    **options,
):
    c = address(contract_address)
    if type(token_id) != int or not 0 <= token_id < 2**256:
        raise ValueError("Expected a valid unsigned token ID.")
    r = Report(c, token_id)
    for key, value in (offer or {}).items():
        if not value:
            continue
        if key in ("seller", "reference"):
            r.offer[key] = address(value.strip())
        elif key == "ask":
            if not re.fullmatch(
                r"[0-9]{1,40}(?:\.[0-9]{1,30})? [a-zA-Z0-9]{2,12}", value.strip()
            ):
                raise ValueError("Enter an amount and currency, for example 2.5 ETH.")
            r.offer[key] = value.strip()
    scan = Run(offline=offline, archive=archive, deep=deep, **options)

    def say(text, kind="find", **extra):
        """A line for the live progress panel. Never allowed to break the scan."""
        try:
            progress(None, None, dict(kind=kind, text=text, calls=scan.calls, **extra))
        except TypeError:
            pass
        except Exception:
            pass

    scan.say = say
    sections = [
        ("history", "Custody record"),
        ("wash", "Price integrity"),
        ("title", "Theft and recovery"),
        ("authenticity", "Collection identity"),
        ("permanence", "Artwork availability"),
        ("contract", "Contract controls"),
        ("seller", "Counterparties"),
    ]
    r.checks = [Check(*x) for x in sections]
    h, w, t, a, p, k, s = r.checks
    try:
        progress("Resolving asset", 0.03)
        if not scan.archive:
            block = scan.attempt(
                h,
                "Chain snapshot",
                lambda: scan.es(
                    module="proxy",
                    action="eth_getBlockByNumber",
                    tag="latest",
                    boolean="false",
                    mutable=True,
                ),
            )
            if isinstance(block, dict):
                scan.head = scan.attempt(
                    h, "Block height", lambda: int(block["number"], 16)
                )
                scan.head_hash = block.get("hash", "")
        r.standard = scan.attempt(
            h, "Interface", lambda: chain.standard(scan, c), "Unknown"
        )
        if r.standard == "Unknown":
            # A missing interface call must not hide indexed evidence. Inspect only the
            # matching ERC-721 log shape. Keep the provisional standard visible.
            if scan.attempt(
                h,
                "Indexed evidence",
                lambda: history.logs(scan, c, token_id, "ERC721", h),
            ):
                r.standard = "ERC721"
                h.gap(
                    "Provisional ERC-721 interpretation based on indexed logs. Interface unverified."
                )
        r.name = scan.attempt(a, "Name", lambda: chain.call(scan, c, "name()"), "")[
            :180
        ]
        symbol = scan.attempt(a, "Symbol", lambda: chain.call(scan, c, "symbol()"), "")[
            :80
        ]
        if r.standard == "ERC721":
            r.owner = scan.attempt(
                s,
                "Holder",
                lambda: chain.call(
                    scan,
                    c,
                    "ownerOf(uint256)",
                    chain.u256(token_id),
                    "address",
                    tag=hex(scan.head) if scan.head else "latest",
                ),
                "",
            )
            if not r.owner and scan.head:
                r.owner = scan.attempt(
                    s,
                    "Latest holder",
                    lambda: chain.call(
                        scan, c, "ownerOf(uint256)", chain.u256(token_id), "address"
                    ),
                    "",
                )
        progress("Reading marketplace records", 0.1)
        nft = scan.attempt(
            a,
            "Marketplace item",
            lambda: scan.os(f"/chain/ethereum/contract/{c}/nfts/{token_id}")["nft"],
        )
        if (
            not isinstance(nft, dict)
            or str(nft.get("identifier")) != str(token_id)
            or str(nft.get("contract")).lower() != c
        ):
            nft = None
            a.gap("No matching marketplace item.")
        col = None
        if nft:
            if (
                nft.get("token_standard")
                and str(nft.get("token_standard")).upper() != r.standard
            ):
                h.gap(
                    "Reported token standard differs across sources. Check the asset interface."
                )
            img = nft.get("display_image_url") or nft.get("image_url") or ""
            if isinstance(img, str) and img.startswith("https://"):
                r.image = img[:500]
            slug = nft.get("collection") or ""
            if isinstance(slug, str) and re.fullmatch("[A-Za-z0-9._-]{1,180}", slug):
                r.collection = slug
                col = scan.attempt(
                    a, "Collection", lambda: scan.os("/collections/" + slug)
                )
                stats = scan.attempt(
                    w,
                    "Current floor",
                    lambda: scan.os("/collections/" + slug + "/stats")["total"],
                )
                if (
                    isinstance(stats, dict)
                    and stats.get("floor_price")
                    and stats.get("floor_price_symbol") in ("ETH", "WETH")
                ):
                    r.floor = f"{stats['floor_price']} {stats['floor_price_symbol']}"
        tasks = [
            (h, lambda: history.inventory(scan, r, h)),
            (a, lambda: authenticity.run(scan, r, a, col, symbol)),
            (k, lambda: contract.run(scan, r, k)),
            (p, lambda: permanence.run(scan, r, p, nft)),
            (h, lambda: history.enrich(scan, r, h)),
            (h, lambda: history.reconcile(scan, r, h)),
            (t, lambda: title.run(scan, r, t, nft)),
            (w, lambda: wash.run(scan, r, w)),
            # After wash: counterparties can cite the linked-wallet result.
            (s, lambda: seller.run(scan, r, s)),
        ]
        saved = None
        for i, (check, fn) in enumerate(tasks):
            progress(check.title, 0.08 + 0.05 * i)
            if check is w and saved is None:
                saved = [(m, {k: copy.deepcopy(getattr(m, k)) for k in MUTABLE}) for m in r.moves]
            scan.attempt(check, check.title, fn)
            if fn is tasks[0][1] and r.moves:
                say(f"{len(r.moves)} transfers found", "stat", transfers=len(r.moves), sales=0)
                order = list(dict.fromkeys(a for m in r.moves for a in (m.frm, m.to) if a != chain.ZERO))
                say("", "ring", wallets=order, edges=[[order.index(m.frm), order.index(m.to)] for m in r.moves
                                                      if m.frm in order and m.to in order and m.frm != m.to][:600])
        if r.moves:
            say(f"{len(r.sales)} sales decoded from marketplace settlements", "stat", transfers=len(r.moves), sales=len(r.sales))
        if h.gaps:
            s.gap("See custody coverage for historical address limitations.")
        # Widen the search when the first pass found a risk indicator (escalate.py).
        reasons = escalate.indicators(r) if r.moves else []
        widened = bool(r.moves) and bool(reasons or deep)
        if widened:
            say("; ".join(reasons) if reasons else "requested", "widen")
            progress("Widening the search", 0.55)
            scan.deep = True
            if options.get("seconds") is None:
                scan.deadline = max(scan.deadline, time.monotonic() + WIDEN_SECONDS)
            if options.get("limit") is None:
                scan.limit = max(scan.limit, scan.calls + WIDEN_LOOKUPS)
            for m, kept in saved or []:
                for k, v in kept.items():
                    setattr(m, k, v)
            r.clusters = []
            w2, s2 = Check(w.key, w.title), Check(s.key, s.title)
            r.checks[r.checks.index(w)], r.checks[r.checks.index(s)] = w2, s2
            w, s = w2, s2
            progress("Reading every wallet's funding", 0.6)
            scan.attempt(w, w.title, lambda: wash.run(scan, r, w))
            progress("Following the money between wallets", 0.7)
            scan.attempt(w, "Wallet links", lambda: investigate.run(scan, r, w))
            # name lookups belong to counterparty screening, not to price evidence
            for g in [x for x in w.gaps if x.startswith(("OpenSea profile", "ENS name"))]:
                w.gaps.remove(g)
                s.gap(g)
            escalate.apply_wash(r, w)
            escalate.apply_title(r, t)
            progress("Screening counterparties", 0.92)
            scan.attempt(s, s.title, lambda: seller.run(scan, r, s))
            escalate.apply_seller(r, s)
            if h.gaps:
                s.gap("See custody coverage for historical address limitations.")
        r.escalation = escalate.summary(reasons, widened, deep and not reasons, r.investigation or {})
        r.sources = sorted(scan.sources.values(), key=lambda x: (x["source"], x["id"]))
        dates = [x["timestamp"] for x in r.sources if "timestamp" in x]
        r.snapshot = dict(
            mode="Archive" if archive else "Offline" if offline else "Live",
            generated=utc(time.time()),
            block=scan.head,
            block_hash=scan.head_hash,
            earliest=utc(min(dates)) if dates else "",
            latest=utc(max(dates)) if dates else "",
            requests=scan.calls,
            deep=deep,
            widened=widened,
            scope="Chain reads and marketplace data may have different observation times. See source ledger.",
            rules="2.0",
            registry="2026-12-14",
        )
        progress("Ready", 1.0)
        return r
    finally:
        scan.close()
