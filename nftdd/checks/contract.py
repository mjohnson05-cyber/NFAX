"""Bounded source and state observations. Never certify absence of powers.

Powers are found by data flow in the verified source (checks/source.py): an
admin-only function that writes state tokenURI() reads can change the artwork;
one that writes state the transfer path checks can restrict transfers. The
address each function compares its caller against is then read on chain.
Names are used only when the source cannot be traced.
"""

import json
import re

from .. import chain, wallets
from ..data import DataError
from ..models import short, utc
from .source import TRANSFER_ENTRIES, Source

ROLE_READ = {"admin": "Admin address", "getAdmins": "Admin addresses", "getRoleMemberCount": "Wallets holding the admin role"}
OPENSEA_FILTER = "0x000000000000aaeb6d7670e522a718067333cd4e"
OWNERSHIP = chain.topic("OwnershipTransferred(address,address)")
SAFE_EXEC = "0x6a761202"
SAFE_ARGS = ["address", "uint256", "bytes", "uint8", "uint256", "uint256", "uint256", "address", "address", "bytes"]
WHO = {"wallet": "one ordinary wallet", "contract": "a contract, often a multisig or DAO", "nobody": "nobody (zero address)", "unknown": "not resolved"}
POWER = {"art": "Can change the artwork / metadata", "transfer": "Can restrict transfers"}


def run(scan, r, c):
    a = r.contract
    info = None
    visited = set()
    for depth in range(4):
        if a in visited:
            c.gap("Implementation cycle.")
            return
        visited.add(a)
        records = scan.es(
            module="contract", action="getsourcecode", address=a, mutable=True
        )
        if not records or not records[0].get("SourceCode"):
            c.gap(f"Published source unavailable for {short(a)}.")
            return
        info = records[0]
        impl = (info.get("Implementation") or "").lower()
        if info.get("Proxy") not in ("1", "2"):
            break
        c.test("Upgradeable proxy", f"yes, logic at {impl[:10]}…", "flag", [impl] if impl else [])
        c.add(
            "The contract is upgradeable, so whoever controls upgrades can replace its rules.", "Review", [a, impl]
        )
        if not re.fullmatch("0x[a-f0-9]{40}", impl):
            c.gap("Implementation unavailable.")
            return
        a = impl
    else:
        c.gap("Implementation depth limit.")
        return
    c.add("Published source retrieved for " + short(a) + ".", evidence=[a])
    if a == r.contract:
        c.test("Upgradeable proxy", "no", "pass")
    abi = json.loads(info["ABI"])
    functions = {x["name"]: x for x in abi if x.get("type") == "function"}
    source = info["SourceCode"]
    if source.startswith("{"):
        try:
            obj = json.loads(source[1:-1] if source.startswith("{{") else source)
            source = "\n".join(
                v.get("content", "")
                for v in obj.get("sources", obj).values()
                if isinstance(v, dict)
            )
        except ValueError:
            pass
    source = re.sub(r"/\*.*?\*/|//[^\n]*", " ", source, flags=re.S)
    holder = "unknown"
    owner = None
    if "owner" in functions:
        owner = scan.attempt(
            c, "Owner", lambda: chain.call(scan, r.contract, "owner()", typ="address")
        )
        if owner == chain.ZERO:
            holder = "renounced"
            c.add(
                "The owner role has been renounced. Separate admin roles may remain.",
                evidence=[owner],
            )
        elif owner:
            kind = scan.attempt(c, "Owner type", lambda: chain.role(scan, owner))
            holder = (
                "wallet"
                if kind in ("No code", "Delegated")
                else "contract"
                if kind == "Contract"
                else "unknown"
            )
            c.add(
                f"Owner: {owner} ({WHO[holder]}).",
                evidence=[owner],
            )
        c.test(
            "Owner (admin key)",
            {"renounced": "renounced (zero address)", "wallet": f"{short(owner)} · single wallet", "contract": f"{short(owner)} · contract (multisig or DAO)", "unknown": short(owner) if owner else "could not read"}[holder],
            "pass" if holder in ("renounced", "contract") else "info",
            [owner] if owner and owner != chain.ZERO else [],
        )
    else:
        c.gap("The contract has no standard owner() function.")
        c.test("Owner (admin key)", "no owner() function", "na")
    for method, typ, args in [
        ("admin", "address", ""),
        ("getAdmins", "address[]", ""),
        ("getRoleMemberCount", "uint256", chain.u256(0)),
    ]:
        if method in functions:
            value = scan.attempt(
                c,
                method,
                lambda: chain.call(
                    scan,
                    r.contract,
                    method + ("(bytes32)" if args else "()"),
                    args,
                    typ,
                ),
            )
            if value is not None:
                c.add(f"{ROLE_READ.get(method, method + '()')}: {str(value)[:500]}.")
    frozen = flags(scan, r, c, functions)
    src = Source(source, info.get("ContractName", ""), abi)
    traced = src.ok and src.metadata_state() is not None
    if traced:
        Powers(scan, r, c, src, owner).run()
    else:
        c.gap("The source could not be traced, so powers are matched by function name only.")
        by_name(c, functions, source, holder, frozen, a, owner)
    names(c, functions, source, a, skip=("Rendering and metadata", "Transfer restrictions", "Supply") if traced else ())
    if any(x in functions for x in ("diamondCut", "facets")):
        c.gap("Facet routing unresolved.")
    c.scope = (
        "Verified source read for admin-only functions that write what tokenURI() returns or what the transfer path checks, "
        "the addresses those functions accept as callers, lock flags, and direct past calls from those addresses. "
        "Inheritance is flattened; assembly, delegatecall and external logic are not followed."
    )


def flags(scan, r, c, functions):
    """Getters named like freeze or pause flags, read as observations."""
    frozen = False
    for name, fn in functions.items():
        if fn.get("stateMutability") not in ("view", "pure"):
            continue
        if not re.fullmatch(
            "(?:is)?(?:(?:metadata|descriptor|contract|uri|baseuri)?(?:is)?(?:locked|frozen)|paused|nestingStarted)",
            name,
            re.I,
        ):
            continue
        args = fn.get("inputs", [])
        if args and [i.get("type") for i in args] != ["uint256"]:
            continue
        typ = (fn.get("outputs") or [{}])[0].get("type", "")
        if typ not in ("bool", "uint256"):
            continue
        v = scan.attempt(
            c,
            name,
            lambda: chain.call(
                scan,
                r.contract,
                name + ("(uint256)" if args else "()"),
                chain.u256(r.token_id) if args else "",
                typ,
            ),
        )
        if v is not None:
            if v is True and re.search("locked|frozen", name, re.I):
                frozen = True
            if re.search("locked|frozen", name, re.I):
                c.test(f"Freeze flag {name}()", str(v).lower(), "pass" if v is True else "info")
            c.add(
                f"{name}() returns {str(v).lower()}.",
                evidence=[r.contract],
            )
    return frozen


CATEGORIES = {
    "Rendering and metadata": r"uri|renderer|rendering|metadata|descriptor|image|script|baseurl|animation|reveal",
    "Roles and upgrades": r"admin|role|upgrade|diamondcut|extension|implementation",
    "Transfer restrictions": r"pause|blocklist|blacklist|nesting|freeze|forceTransfer|locktransfer",
    "Supply": r"mint|airdrop|burn|reserve",
}
LABEL = {"Rendering and metadata": POWER["art"], "Roles and upgrades": "Can change roles or code", "Transfer restrictions": "Can pause or block transfers", "Supply": "Can mint or burn"}


def matching(functions, source, pattern):
    out = []
    for name, fn in functions.items():
        if (
            fn.get("stateMutability") in ("view", "pure")
            or not re.search(pattern, name, re.I)
            or re.search("contracturi|blacklistextension", name, re.I)
        ):
            continue
        heads = re.findall(
            r"function\s+" + re.escape(name) + r"\s*\([^)]*\)([^;{}]{0,400})\{",
            source,
        )
        mods = sorted(set(re.findall(r"\bonly\w+", " ".join(heads))))
        out.append(name + (" (" + ", ".join(mods) + ")" if mods else ""))
    return out


def names(c, functions, source, a, skip=()):
    for label, pattern in CATEGORIES.items():
        if label in skip:
            continue
        matches = matching(functions, source, pattern)
        if matches:
            c.test(LABEL[label], listing(matches), "info")
            c.add(f"{label}: " + ", ".join(sorted(matches)[:12]) + ".", "Context", [a], "Inferred")


def by_name(c, functions, source, holder, frozen, a, owner):
    """Fallback when the source cannot be traced: the earlier name match."""
    for label in ("Rendering and metadata", "Transfer restrictions"):
        matches = matching(functions, source, CATEGORIES[label])
        if not matches:
            continue
        flag = holder == "wallet" and not frozen
        c.test(LABEL[label], listing(matches), "flag" if flag else "info")
        c.add(
            (
                f"One ordinary wallet, {short(owner)}, can "
                + ("change the artwork or its metadata" if label == "Rendering and metadata" else "restrict transfers")
                + ", and nothing shows that power is frozen. Functions: "
                if flag
                else f"{label}: "
            )
            + ", ".join(sorted(matches)[:12])
            + ".",
            "Review" if flag else "Context",
            [a],
            "Inferred",
        )


def listing(xs, n=4):
    xs = sorted(xs)
    return ", ".join(xs[:n]) + (f" +{len(xs) - n}" if len(xs) > n else "")


class Powers:
    def __init__(self, scan, r, c, src, owner):
        self.scan, self.r, self.c, self.src = scan, r, c, src
        self.cache = {"owner": owner} if owner else {}
        self.kinds = {}

    def read(self, getter, typ, args=""):
        key = (getter, args)
        if key not in self.cache:
            sig = getter + "(" + ",".join(i["type"] for i in self.src.abi[getter].get("inputs", [])) + ")"
            self.cache[key] = self.scan.attempt(
                self.c, getter + "()", lambda: chain.call(self.scan, self.r.contract, sig, args, typ)
            )
        return self.cache[key]

    def kind(self, a):
        if a in (chain.ZERO, chain.DEAD):
            return "nobody"
        if a not in self.kinds:
            k = self.scan.attempt(self.c, "Caller type", lambda: chain.role(self.scan, a))
            self.kinds[a] = "wallet" if k in ("No code", "Delegated") else "contract" if k == "Contract" else "unknown"
        return self.kinds[a]

    def resolve(self, guard):
        """(label, [addresses] or None when the callers cannot be listed)."""
        kind, expr = guard
        src = self.src
        if kind == "address":
            g = expr if expr in src.abi and not src.abi[expr].get("inputs") else src.getter(expr)
            if not g:
                return f"{expr} (private)", None
            if g == "owner" and "owner" in self.cache:
                v = self.cache["owner"]
            else:
                v = self.read(g, "address")
            return f"{g}()", [v] if v else None
        if kind == "role":
            rid = src.role_id(expr)
            name = re.sub(r"\s*\(\s*\)$", "", expr)
            if rid and "getRoleMemberCount" in src.abi and "getRoleMember" in src.abi:
                n = self.read("getRoleMemberCount", "uint256", rid)
                if n is None:
                    return f"role {name}", None
                members = [self.read("getRoleMember", "address", rid + chain.u256(i)) for i in range(min(n, 5))]
                if n > 5 or None in members:
                    self.c.gap(f"Only the first 5 of {n} holders of {name} were read.")
                return f"role {name}", [m for m in members if m]
            return f"role {name}", None
        if kind == "list":
            return f"addresses listed in {expr}", None
        if kind == "mapped":
            return f"an address stored per item in {expr}", None
        return f"addresses approved by {expr}()", None

    def blocked(self, name):
        for getter, when in self.src.locks(name):
            v = self.read(getter, "bool")
            if v is not None and v == when:
                return f"{getter}() is {str(v).lower()}"
        return None

    def run(self):
        src, c = self.src, self.c
        meta = src.metadata_state() or set()
        gates, external, switches = src.transfer_gates()
        powers = {"art": {}, "transfer": {}}
        open_writers = []
        for n, fn in src.abi.items():
            if fn.get("stateMutability") in ("view", "pure") or n in TRANSFER_ENTRIES or n not in src.functions:
                continue
            if any(m in ("initializer", "reinitializer") for f in src.functions[n] for m, _ in f["mods"]):
                continue
            if src.minting(n):
                continue
            w = src.writes(src.closure([n]))
            hit = {"art": w & meta, "transfer": w & gates}
            if not any(hit.values()):
                continue
            g = src.guards(n)
            if not g:
                open_writers.append(n)
                continue
            for k, v in hit.items():
                if v:
                    powers[k][n] = (g, v)
        self.state(gates, external, switches)
        history = {}
        for k in ("art", "transfer"):
            history[k] = self.report(k, powers[k])
        if open_writers:
            c.add(
                "Functions without a recognized caller check also write this state: "
                + ", ".join(sorted(open_writers)[:8])
                + ". They may be limited to the token holder or by other conditions.",
                "Context",
                [self.r.contract],
                "Inferred",
            )
        self.past(powers)

    def report(self, k, found):
        c = self.c
        if not found:
            c.test(POWER[k], "no admin function found in the source", "pass")
            return
        active, locked = {}, []
        for n, (guards, _) in found.items():
            why = self.blocked(n)
            if why:
                locked.append(f"{n}() ({why})")
            else:
                active[n] = guards
        holders, unresolved = {}, []
        for n, guards in active.items():
            for gd in guards:
                label, addrs = self.resolve(gd)
                if addrs is None:
                    unresolved.append(label)
                    continue
                for x in addrs:
                    holders.setdefault(x, (label, self.kind(x), set()))[2].add(n)
        if locked:
            c.add("Locked now: " + ", ".join(sorted(locked)[:8]) + ".", "Context", [self.r.contract])
        if not active:
            c.test(POWER[k], "locked: " + listing([x.split(" (")[0] for x in locked], 3), "pass")
            return
        wallets_ = {x: v for x, v in holders.items() if v[1] == "wallet"}
        fns = listing([f"{n}()" for n in active], 3)
        if wallets_:
            x, (label, _, via) = next(iter(wallets_.items()))
            c.test(POWER[k], f"{fns} · {label} {short(x)} (single wallet)", "flag", list(wallets_))
            c.add(
                f"One ordinary wallet, {x} ({label}), can "
                + ("change the artwork or its metadata" if k == "art" else "restrict or redirect transfers")
                + " through "
                + ", ".join(f"{n}()" for n in sorted(via)[:6])
                + ", and nothing in the contract has locked that function.",
                "Review",
                [x, self.r.contract],
                "Inferred",
            )
            return
        who = [f"{label} {short(x)} ({WHO[kd]})" for x, (label, kd, _) in holders.items()] + sorted(set(unresolved))
        c.test(POWER[k], f"{fns} · " + "; ".join(who[:3]), "pass" if holders and not unresolved and all(v[1] == "nobody" for v in holders.values()) else "info", list(holders))
        c.add(
            ("Rendering and metadata" if k == "art" else "Transfer restrictions")
            + ": "
            + ", ".join(f"{n}()" for n in sorted(active)[:12])
            + ". Callers: "
            + "; ".join(who[:6])
            + ".",
            "Context",
            [self.r.contract] + list(holders),
            "Inferred",
        )
        for u in sorted(set(unresolved)):
            c.gap(f"Who may call {fns} could not be listed: {u}.")

    def state(self, gates, external, switches):
        """Whether a transfer check is switched on now, and what it consults."""
        c, src = self.c, self.src
        for getter, (when, direct) in sorted(switches.items()):
            v = self.read(getter, "bool")
            if v is None:
                continue
            on = v == when
            c.test(f"Transfer check {getter}()", str(v).lower(), "flag" if on and direct else "info" if on else "pass")
            if on and direct:
                c.add(f"Transfers are blocked now: {getter}() is {str(v).lower()}.", "Review", [self.r.contract])
            elif on:
                c.add(f"A transfer check is switched on: {getter}() is {str(v).lower()}.", "Context", [self.r.contract])
        for var in sorted(external):
            target = src.address_const(var)
            if not target:
                g = var if var in src.abi and not src.abi[var].get("inputs") else src.getter(var)
                target = self.read(g, "address") if g else None
            if not target or target == chain.ZERO:
                continue
            if target.lower() == OPENSEA_FILTER:
                ops = self.scan.attempt(
                    c,
                    "Operator filter",
                    lambda: chain.call(self.scan, OPENSEA_FILTER, "filteredOperators(address)", chain.word(self.r.contract), "address[]"),
                )
                if ops is None:
                    continue
                c.test("Marketplace block list", f"{len(ops)} operator contracts blocked (OpenSea operator filter)", "flag" if ops else "pass", [OPENSEA_FILTER])
                if ops:
                    c.add(
                        f"The OpenSea operator filter blocks {len(ops)} marketplace or operator contracts from moving tokens in this collection. "
                        "The contract's owner() controls the list.",
                        "Review",
                        [OPENSEA_FILTER, self.r.contract],
                    )
            else:
                c.add(f"Transfers or approvals consult contract {target} ({var}).", "Context", [target])

    def past(self, powers):
        """Direct calls to the power functions from current and former admins."""
        r, c, src, scan = self.r, self.c, self.src, self.scan
        sel = {}
        for k, found in powers.items():
            for n in found:
                s = src.selector(n)
                if s:
                    sel[s] = (k, n)
        if not sel:
            return
        callers = set()
        for v in self.cache.values():
            if isinstance(v, str) and re.fullmatch("0x[0-9a-f]{40}", v) and v not in (chain.ZERO, chain.DEAD):
                callers.add(v)
        if "owner" in src.abi:
            # former owners too: a power can be used and then renounced
            try:
                rows = scan.es(
                    module="logs", action="getLogs", address=r.contract, fromBlock=0,
                    toBlock=scan.head or "latest", topic0=OWNERSHIP, offset=1000, page=1,
                    mutable=not scan.head,
                )
                for l in rows if isinstance(rows, list) else []:
                    for t in l.get("topics", [])[1:3]:
                        try:
                            a = chain.addr(t)
                        except DataError:
                            continue
                        if a not in (chain.ZERO, chain.DEAD):
                            callers.add(a)
            except DataError as e:
                c.gap(f"Past owners · {e}")
        mint = min((m.time for m in r.moves if m.frm == chain.ZERO), default=None)
        calls = []
        for a in sorted(callers)[:4]:
            try:
                for t in wallets.account(scan, a, "txlist", end=scan.head or 99999999):
                    hit = call_of(t, r.contract, sel)
                    if hit:
                        calls.append((int(t["timeStamp"]), hit[0], hit[1], a, t.get("hash", "").lower(), hit[2]))
            except DataError as e:
                c.gap(f"Admin call history for {short(a)} · {e}")
        if len(callers) > 4:
            c.gap(f"Call history read for 4 of {len(callers)} admin addresses.")
        c.gap("Admin calls routed through other contracts (except Safe multisig transactions) are not traced.")
        calls.sort()
        for k in ("art", "transfer"):
            xs = [x for x in calls if x[1] == k]
            after = [x for x in xs if mint is None or x[0] > mint]
            if not xs:
                continue
            label = POWER[k].replace("Can ", "Past calls: ").replace("change", "changes to").replace("restrict", "restrictions on")
            text = "; ".join(f"{utc(t)[:10]} {n}(){(' → ' + v[:60]) if v else ''}" for t, _, n, _, _, v in after[-4:])
            n_after = len(after)
            if k == "art":
                flag = n_after >= 2
                c.test(
                    "Artwork changed after mint",
                    f"{n_after} call{'s' if n_after != 1 else ''} after this token was minted" + (f", latest {utc(after[-1][0])[:10]}" if after else ""),
                    "flag" if flag else "info" if n_after else "pass",
                    [x[4] for x in after[-4:]],
                )
                if n_after:
                    c.add(
                        (f"An admin called functions that change the artwork {n_after} times after this token was minted: " if flag
                         else "An admin called a function that changes the artwork once after this token was minted, as a reveal does: ")
                        + text + ".",
                        "Review" if flag else "Context",
                        [x[4] for x in after[-6:]],
                    )
            else:
                c.test("Transfer rules changed", f"{len(xs)} call{'s' if len(xs) != 1 else ''}, latest {utc(xs[-1][0])[:10]}", "info", [x[4] for x in xs[-4:]])
                c.add("An admin changed the transfer rules: " + "; ".join(f"{utc(t)[:10]} {n}()" for t, _, n, _, _, _ in xs[-4:]) + ".", "Context", [x[4] for x in xs[-4:]])


def call_of(t, contract, sel):
    """(kind, function, first string argument) when a transaction calls a power function,
    directly or as a Safe multisig transaction."""
    data = (t.get("input") or "").lower()
    to = (t.get("to") or "").lower()
    if to == contract and data[:10] in sel:
        k, n = sel[data[:10]]
        return k, n, text_arg(data)
    if data.startswith(SAFE_EXEC) and len(data) > 10 + 64 * 3:
        try:
            target, _, inner = chain.unpack(SAFE_ARGS, "0x" + data[10:])[:3]
        except Exception:
            return None
        inner = "0x" + inner.hex()
        if target.lower() == contract and inner[:10] in sel:
            k, n = sel[inner[:10]]
            return k, n, text_arg(inner)
    return None


def text_arg(data):
    """The value of a single string argument, for showing what a setter set."""
    try:
        (v,) = chain.unpack(["string"], "0x" + data[10:])
        return v if isinstance(v, str) and v.isprintable() else ""
    except Exception:
        return ""
