"""A contract match answers an identity question only within its stated reference."""

import re
import unicodedata
from difflib import SequenceMatcher

from ..known import FAMOUS
from ..models import utc

def normalize(s):
    s = unicodedata.normalize("NFKC", s).casefold()
    return "".join(
        x
        for x in s.translate(str.maketrans("аеросухіαο0143", "aepocyxiaooiae"))
        if x.isalnum()
    )


STATUS = {"verified": "verified", "approved": "approved", "not_requested": "not verified", "requested": "requested, not yet verified", "disabled": "disabled"}

def run(scan, r, c, col, symbol):
    expected = r.offer.get("reference")
    if expected:
        if expected != r.contract:
            c.add(
                "Address differs from the buyer’s supplied reference.",
                "Priority",
                [expected, r.contract],
                "Observed",
                "Verify which project and edition the listing represents.",
            )
        else:
            c.add(
                "Matches the supplied address. Verify the source of that reference.",
                evidence=[expected],
            )
    verified = (col or {}).get("safelist_status") in ("verified", "approved")
    c.test("Contract name", f"{r.name or 'unnamed'}" + (f" ({symbol})" if symbol else ""), "info", [r.contract])
    if expected:
        c.test("Matches the address you supplied", "yes" if expected == r.contract else f"no, you supplied {expected[:10]}…", "pass" if expected == r.contract else "flag", [expected])
    if r.contract in FAMOUS:
        c.test("Matches a reference contract", f"yes, the genuine {FAMOUS[r.contract]} contract", "pass", [r.contract])
        c.add(
            "Contract matches the local reference for " + FAMOUS[r.contract] + ".",
            evidence=[r.contract],
        )
    else:
        hit = resemblance(r.name, (col or {}).get("name") or "", symbol)
        if hit:
            field, x, name, a = hit
            same = x.strip().lower() == name.lower()
            said = (f"The {field.lower()} is “{x[:100]}”, exactly like the real collection" if same
                    else f"The {field.lower()} “{x[:100]}” resembles {name}")
            c.test("Matches a reference contract", "no", "info")
            c.test(f"{field} imitates a major collection", f"same as {name}" if same else f"“{x[:60]}” vs {name}", "flag" if not verified else "info", [a])
            if verified:
                c.add(
                    f"{said}, but OpenSea verifies this contract as its own collection ({(col or {}).get('collection') or r.collection}). Likely an official companion release.",
                    evidence=[a, r.contract],
                    certainty="Inferred",
                )
            elif col is None:
                c.add(
                    f"{said}, at a different address. OpenSea verification could not be read.",
                    "Review",
                    [a, r.contract],
                    "Inferred",
                )
            else:
                c.add(
                    f"{said}, but this is a different contract and OpenSea does not verify it. Likely a counterfeit.",
                    "Priority",
                    [a, r.contract],
                    "Inferred",
                )
        else:
            c.test("Matches a reference contract", "no", "info")
            c.test("Imitates a major collection", "no", "pass")
        if not hit and not expected:
            c.add(
                "The name matches no collection on NFAX's reference list."
                + (" OpenSea verifies this collection." if verified else "")
            )
    status = (col or {}).get("safelist_status")
    c.test("OpenSea collection verification", STATUS.get(status, status) if status else ("not available" if col is None else "unspecified"), "pass" if verified else "na" if col is None else "info")
    if col:
        if col.get("is_disabled"):
            c.add(
                "Marketplace collection restriction observed. Reason unverified.",
                "Review",
            )
        c.add(
            "OpenSea collection status · "
            + str(STATUS.get(col.get("safelist_status"), col.get("safelist_status")) or "unspecified")
        )
    else:
        c.gap("Marketplace collection unavailable.")
    info = scan.attempt(
        c,
        "Deployment date",
        lambda: scan.es(
            module="contract",
            action="getcontractcreation",
            contractaddresses=r.contract,
        ),
    )
    if info and info[0].get("timestamp"):
        c.add("Contract deployed " + utc(int(info[0]["timestamp"]))[:10] + ".")
        c.test("Contract deployed", utc(int(info[0]["timestamp"]))[:10], "info")
    c.scope = "Local collection list and audit references · 14 Dec 2026. Names and badges do not authenticate the artist, image rights or authorization."


def resemblance(name, market, symbol):
    """First (field, value, famous name, famous address) that imitates a reference collection."""
    names = {"Contract name": name, "Marketplace name": market, "Symbol": symbol}
    for field, x in names.items():
        if not x:
            continue
        n = normalize(x)
        for a, famous in FAMOUS.items():
            b = normalize(famous)
            alias = "".join(p[0] for p in famous.split()).casefold()
            exact = n == b or (len(alias) >= 4 and n == alias)
            similar = (
                field != "Symbol"
                and min(len(n), len(b)) >= 5
                and (
                    SequenceMatcher(None, n, b).ratio() >= 0.89
                    or famous.casefold() in re.split(r"\s[-|•]\s", x.casefold())
                    or re.search(
                        r"(?<!\w)" + re.escape(famous.casefold()) + r"(?!\w)",
                        x.casefold(),
                    )
                )
            )
            if exact or similar:
                return field, x, famous, a
    return None
