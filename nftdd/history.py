"""Lossless log inventory followed by per-transaction enrichment."""

import re
from collections import defaultdict

from . import chain
from .chain import BATCH, DEAD, SINGLE, TRANSFER_TOPIC, ZERO, addr, num
from .data import DataError
from .events import reconstruct
from .models import Move, short


def logs(run, c, tid, standard, check):
    def scan(topic, lo, hi):
        args = dict(
            module="logs",
            action="getLogs",
            address=c,
            fromBlock=lo,
            toBlock=hi,
            topic0=topic,
            offset=1000,
        )
        if topic == TRANSFER_TOPIC:
            args.update(topic3="0x" + chain.u256(tid), topic0_3_opr="and")
        if run.cancel.is_set():
            check.gap("Log scan canceled.")
            return
        prev = None
        for p in range(1, 11):
            try:
                rows = run.es(**args, page=p, mutable=hi == "latest")
                if not isinstance(rows, list):
                    raise DataError("Invalid log page")
                if rows and rows[0] == prev:
                    raise DataError("Range too large")
                if rows:
                    prev = rows[0]
                yield from rows
                if len(rows) < 1000:
                    return
            except DataError as e:
                if str(e) == "Range too large":
                    break
                check.gap(f"Blocks {lo}–{hi}, page {p} · {e}")
                return
        if hi == "latest" or hi <= lo:
            check.gap(f"Provider limit at blocks {lo}–{hi}")
            return
        mid = (lo + hi) // 2
        yield from scan(topic, lo, mid)
        yield from scan(topic, mid + 1, hi)

    seen = {}
    conflicts = set()
    for topic in [SINGLE, BATCH] if standard == "ERC1155" else [TRANSFER_TOPIC]:
        for l in scan(topic, 0, run.head or "latest"):
            try:
                t = l["topics"]
                if (
                    l.get("removed")
                    or l["address"].lower() != c
                    or t[0] != topic
                    or len(t) != 4
                ):
                    raise ValueError()
                if topic == TRANSFER_TOPIC:
                    if num(t[3]) != tid:
                        raise ValueError()
                    f, d = map(addr, t[1:3])
                    items = [(tid, 1)]
                else:
                    f, d = map(addr, t[2:4])
                    if topic == SINGLE:
                        items = [chain.unpack(["uint256", "uint256"], l["data"])]
                    else:
                        ids, qs = chain.unpack(["uint256[]", "uint256[]"], l["data"])
                        if len(ids) != len(qs):
                            raise ValueError()
                        items = zip(ids, qs, strict=True)
                for j, (i, q) in enumerate(items):
                    if i != tid:
                        continue
                    m = Move(
                        l["transactionHash"].lower(),
                        num(l["blockNumber"]),
                        num(l["timeStamp"]),
                        num(l["logIndex"]),
                        f,
                        d,
                        str(q),
                        j,
                        l.get("blockHash", ""),
                    )
                    if (
                        not re.fullmatch("0x[a-f0-9]{64}", m.tx)
                        or not 0 < m.time < 253402300800
                    ):
                        raise ValueError()
                    if f == ZERO:
                        m.kind = "Mint"
                    elif d == ZERO:
                        m.kind = "Burn"
                    elif d == DEAD:
                        m.kind = "Sink transfer"
                    if m.id in seen and seen[m.id] != m:
                        check.gap(
                            "Conflicting block or log identities. Disputed movements excluded."
                        )
                        conflicts.add(m.id)
                        del seen[m.id]
                    if m.id not in conflicts:
                        seen[m.id] = m
            except Exception:
                check.gap("Malformed or unexpected transfer log")
    return sorted(seen.values(), key=lambda m: (m.block, m.index, m.batch))


def inventory(run, r, check):
    if r.standard not in ("ERC721", "ERC1155"):
        check.state = "Unsupported"
        check.gap("No validated movement adapter for this interface.")
        return
    r.moves = logs(run, r.contract, r.token_id, r.standard, check)
    ms = r.moves
    if not ms:
        check.gap("No matching logs available. Existence and history unresolved.")
        return
    if ms[0].frm != ZERO:
        check.gap("Earliest observed event is not a mint.")
    if r.standard == "ERC721":
        for a, b in zip(ms, ms[1:]):
            if a.to != b.frm:
                check.gap(f"Custody gap before {short(b.tx)}")
        if ms[-1].kind == "Burn":
            check.add("The NFT was burned (sent to the zero address) in its last recorded transfer.", "Priority", [ms[-1].id])
        elif ms[-1].to == DEAD:
            check.add(
                "The last recipient is a burn-style address; the NFT is probably destroyed.",
                "Review",
                [ms[-1].id],
            )
        if r.owner and r.owner != ms[-1].to:
            check.gap("Latest holder read disagrees with the final observed transfer.")
        if not r.owner and ms[-1].to != ZERO:
            check.gap("Current holder could not be reconciled.")
    else:
        balances = defaultdict(int)
        for m in ms:
            balances[m.frm] -= int(m.quantity)
            balances[m.to] += int(m.quantity)
            if m.frm != ZERO and balances[m.frm] < 0:
                check.gap(
                    "Edition balance went negative. Earlier events may be missing."
                )
        check.add(
            f"Edition ledger · {sum(1 for a, b in balances.items() if a != ZERO and b > 0)} positive observed balances. Units cannot be followed individually."
        )
    check.add(
        f"{len(ms)} movements in {len({m.tx for m in ms})} transactions.",
        evidence=[ms[0].id, ms[-1].id],
    )


def enrich(run, r, check):
    groups = defaultdict(list)
    for m in r.moves:
        groups[m.tx].append(m)

    def load(h):
        moves = groups[h]
        try:
            tx = run.es(module="proxy", action="eth_getTransactionByHash", txhash=h)
            if tx.get("hash", "").lower() != h:
                raise DataError("Transaction mismatch")
            for m in moves:
                m.sender = tx["from"].lower()
                m.target = (tx.get("to") or "").lower()
            if all(m.kind in ("Burn", "Mint") for m in moves) and (
                run.archive or not num(tx.get("value"))
            ):
                for m in moves:
                    m.notes.append(
                        "Issuance or burn. Primary consideration unverified."
                    )
                    if num(tx.get("value")):
                        from .events import leg

                        m.legs.append(
                            leg(
                                m.sender,
                                m.target,
                                ZERO,
                                num(tx["value"]),
                                -1,
                                "Transaction value only",
                            )
                        )
                return
            rc = run.es(module="proxy", action="eth_getTransactionReceipt", txhash=h)
            if rc.get("transactionHash", "").lower() != h or (
                moves[0].block_hash and rc.get("blockHash") != moves[0].block_hash
            ):
                raise DataError("Receipt mismatch")
            if not isinstance(rc.get("logs"), list):
                raise DataError("Missing receipt logs")
            indices = {
                num(l["logIndex"]): l
                for l in rc["logs"]
                if l.get("address", "").lower() == r.contract
            }
            if any(m.index not in indices for m in moves):
                raise DataError("Missing custody event in receipt")
            for m in moves:
                t = indices[m.index]["topics"]
                if r.standard == "ERC721" and (
                    t[0] != TRANSFER_TOPIC
                    or addr(t[1]) != m.frm
                    or addr(t[2]) != m.to
                    or num(t[3]) != r.token_id
                ):
                    raise DataError("Receipt movement mismatch")
            reconstruct(r.contract, r.token_id, moves, tx, rc)
            if any(m.kind in ("Unresolved transfer", "Transfer") for m in moves):
                try:
                    internal = run.es(
                        module="account", action="txlistinternal", txhash=h
                    )
                    if internal:
                        from .events import leg

                        for m in moves:
                            for j, x in enumerate(internal):
                                if x.get("isError", "0") == "0" and int(
                                    x.get("value") or 0
                                ):
                                    m.legs.append(
                                        leg(
                                            x["from"].lower(),
                                            x["to"].lower(),
                                            ZERO,
                                            int(x["value"]),
                                            j,
                                            "Internal ETH",
                                        )
                                    )
                                    if m.kind == "Transfer":
                                        m.kind = "Unresolved transfer"
                except DataError as e:
                    for m in moves:
                        m.notes.append("Internal payments unavailable.")
                    check.gap(f"Internal payments · {e}")
        except Exception as e:
            for m in moves:
                m.notes.append("Enrichment unavailable. See coverage.")
            check.gap(
                "Transaction details · "
                + (str(e) if isinstance(e, DataError) else type(e).__name__)
            )

    run.parallel(check, load, reversed(groups), "Transaction lookup")
    check.scope = f"{len(groups)} distinct transactions · raw hops retained"
    unresolved = sum(
        m.kind == "Unresolved transfer" or any("uniquely" in n for n in m.notes)
        for m in r.moves
    )
    if unresolved:
        check.gap(f"Payment could not be determined for {unresolved} transfer{'s' if unresolved != 1 else ''}.")


def reconcile(run, r, check):
    """Record a marketplace observation independently, never use a total to fill a gap."""
    if run.archive or not r.collection:
        return
    from .events import amount
    from decimal import Decimal

    path = f"/events/chain/ethereum/contract/{r.contract}/nfts/{r.token_id}"
    params = {"event_type": "sale", "limit": 50}
    groups = defaultdict(list)
    for m in r.moves:
        groups[m.tx].append(m)
    seen = set()
    for _ in range(20 if run.deep else 2):
        payload = run.os(path, **params)
        if not payload or not isinstance(payload.get("asset_events"), list):
            check.gap("Marketplace sale history unavailable.")
            return
        for e in payload["asset_events"]:
            if e.get("event_type") != "sale":
                continue
            nft = e.get("nft") or {}
            if (
                e.get("chain") != "ethereum"
                or str(nft.get("contract")).lower() != r.contract
                or str(nft.get("identifier")) != str(r.token_id)
            ):
                check.gap("Marketplace returned an unrelated item.")
                continue
            h = e["transaction"].lower()
            ms = groups.get(h, [])
            if not ms:
                check.gap(f"Marketplace sale outside recovered history · {short(h)}")
                continue
            ref = e.get("order_hash")
            linked = [m for m in ms if m.order and m.order == ref]
            if not linked:
                linked = [
                    m
                    for m in ms
                    if m.frm == str(e.get("seller")).lower()
                    and m.to == str(e.get("buyer")).lower()
                ]
            if len(linked) != 1:
                ms[0].notes.append("Marketplace sale exists. Delivery path unresolved.")
                check.gap("Marketplace sale could not be uniquely linked.")
                continue
            m = linked[0]
            pay = e["payment"]
            v, s = amount(int(pay["quantity"]), pay["token_address"].lower())
            m.context.append(f"OpenSea record · {v} {s}")
            if m.amount and (Decimal(m.amount) != Decimal(v) or s != m.currency):
                m.signals.append("Marketplace amount or currency differs")
                check.add(
                    f"Marketplace reports {v} {s}, settlement shows {m.price}.",
                    "Review",
                    [m.id],
                    "Disputed",
                    "Review fees, wrapping, order size and financing.",
                )
            elif not m.sale:
                check.gap("Marketplace reports a sale without a matched settlement.")
                m.notes.append("Marketplace-only price excluded from comparisons.")
        cursor = payload.get("next")
        if not cursor:
            return
        if cursor in seen:
            break
        seen.add(cursor)
        params["next"] = cursor
    check.gap("Marketplace events truncated.")
