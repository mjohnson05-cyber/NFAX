"""Static reading of verified Solidity source for the contract-controls check.

It answers two questions from data flow rather than function names:
which admin-only functions write state that tokenURI()/uri() reads, or state that
the transfer and approval path checks; and which address each of those functions
compares the caller against. It is a pattern reader, not a compiler: inheritance
is flattened, overloads are merged, and assembly, delegatecall and external
logic are not followed. Callers report what it could not resolve.
"""

import re

from eth_hash.auto import keccak

SENDER = r"(?:msg\.sender|_msgSender\w*\(\s*\))"
KEYWORDS = set(
    """public external internal private view pure payable virtual override returns
    memory calldata storage constant immutable if else for while do return require
    assert revert emit new delete try catch unchecked function modifier event error
    struct enum mapping address bool string bytes uint int true false this super
    type abi keccak256 sha256 ecrecover block msg tx gasleft selfdestruct
    assembly using is contract library interface""".split()
)
TRANSFER_ENTRIES = (
    "transferFrom", "safeTransferFrom", "approve", "setApprovalForAll",
    "safeBatchTransferFrom",
)
METADATA_ENTRIES = ("tokenURI", "uri")
MINT = re.compile(r"\b_(?:safe)?mint\w*\s*\(|\bemit\s+Transfer(?:Single|Batch)?\s*\([^;]*address\s*\(\s*0\s*\)", re.I)


def match(s, i, o="{", c="}"):
    """Index just past the bracket that closes the one at s[i]."""
    depth = 0
    for j in range(i, len(s)):
        if s[j] == o:
            depth += 1
        elif s[j] == c:
            depth -= 1
            if depth == 0:
                return j + 1
    return len(s)


def calls(text):
    return set(re.findall(r"(?<![\w.$])(\w+)\s*\(", text)) | set(
        re.findall(r"\b(?:super|this)\s*\.\s*(\w+)\s*\(", text)
    )


def words(text):
    return set(re.findall(r"(?<![\w.$])([A-Za-z_]\w*)\b", text))


def conditions(text):
    """The expressions of require(), assert() and if () in a body."""
    out = []
    for m in re.finditer(r"\b(require|assert|if)\s*\(", text):
        i = m.end() - 1
        out.append(text[i + 1 : match(text, i, "(", ")") - 1])
    return out


def unguard(text):
    """A body without its require/assert/revert guards, for what a getter returns."""
    out, i = [], 0
    for m in re.finditer(r"\b(require|assert|if)\s*\(", text):
        if m.start() < i:
            continue
        j = match(text, m.end() - 1, "(", ")")
        if m.group(1) == "if":
            rest = text[j:]
            k = re.match(r"\s*(?:\{\s*)?revert\b[^;]*;\s*\}?", rest)
            if not k:
                continue
            j += k.end()
        out.append(text[i : m.start()])
        i = j
    out.append(text[i:])
    return "".join(out)


class Source:
    def __init__(self, source, name, abi):
        self.ok = False
        self.abi = {x["name"]: x for x in abi if x.get("type") == "function"}
        self.functions, self.modifiers, self.vars, self.consts = {}, {}, {}, {}
        if "pragma solidity" not in source and not re.search(r"\bcontract\s+\w+", source):
            return
        literals = []

        def keep(m):
            literals.append(m.group(0)[1:-1])
            return f'"{len(literals) - 1}"'

        src = re.sub(r'"(?:[^"\\\n]|\\.)*"|\'(?:[^\'\\\n]|\\.)*\'', keep, source)
        self.literals = literals
        units = {}
        for m in re.finditer(r"\b(abstract\s+contract|contract|library|interface)\s+(\w+)([^{;]*)\{", src):
            if m.group(1) == "interface":
                continue
            end = match(src, m.end() - 1)
            bases = re.findall(r"(\w+)\s*(?:\([^)]*\))?\s*(?:,|$)", re.sub(r"^\s*is\s+", "", m.group(3).strip()))
            units.setdefault(m.group(2), (bases if m.group(3).strip().startswith("is") else [], src[m.end() : end - 1], m.group(1)))
        if name not in units:
            return
        order, seen = [], set()

        def walk(u):
            if u in seen or u not in units:
                return
            seen.add(u)
            order.append(u)
            for b in reversed(units[u][0]):
                walk(b)

        walk(name)
        for u in [x for x, v in units.items() if v[2] == "library"]:
            if u not in seen:
                order.append(u)
        self.order = order
        for u in order:
            self._unit(units[u][1], library=units[u][2] == "library")
        self.ok = bool(self.functions)

    def _unit(self, body, library=False):
        rest, i = [], 0
        for m in re.finditer(r"\b(function|modifier|constructor|fallback|receive|struct|enum|event|error)\b\s*(\w*)", body):
            if m.start() < i:
                continue
            kind, name = m.group(1), m.group(2)
            j = m.end()
            params = ""
            if kind in ("function", "modifier", "constructor", "fallback", "receive", "event", "error"):
                p = body.find("(", j)
                semi, brace = body.find(";", j), body.find("{", j)
                if p != -1 and (p < brace or brace == -1) and (p < semi or semi == -1):
                    k = match(body, p, "(", ")")
                    params, j = body[p + 1 : k - 1], k
            semi, brace = body.find(";", j), body.find("{", j)
            rest.append(body[i : m.start()])
            if brace != -1 and (semi == -1 or brace < semi) and kind not in ("event", "error"):
                end = match(body, brace)
                attrs, text = body[j:brace], body[brace + 1 : end - 1]
            else:
                end, attrs, text = (semi + 1 if semi != -1 else len(body)), body[j : max(semi, j)], None
            i = end
            if text is None or library and kind == "modifier":
                continue
            if kind == "function":
                self.functions.setdefault(name, []).append(
                    dict(name=name, params=params, attrs=attrs, body=text, mods=self._mods(attrs),
                         view=bool(re.search(r"\b(view|pure)\b", attrs)), library=library)
                )
            elif kind == "modifier":
                self.modifiers.setdefault(name, text)
        rest.append(body[i:])
        if library:
            return
        for stmt in "".join(rest).split(";"):
            s = " ".join(stmt.split())
            if not s or s.startswith(("using ", "pragma ", "import ")):
                continue
            d = re.match(r"^(mapping\s*\(.*\)|address\s+payable|[\w.]+(?:\s*\[\s*\w*\s*\])*)\s+((?:(?:public|private|internal|constant|immutable|override|transient)\s+)*)(\w+)\s*(?:=\s*(.*))?$", s)
            if not d:
                continue
            typ, flags, var, init = d.groups()
            if var in self.vars or var in KEYWORDS:
                continue
            fixed = "constant" in flags or "immutable" in flags
            self.vars[var] = dict(type=typ, public="public" in flags, fixed=fixed)
            if fixed and init:
                self.consts[var] = init

    def _mods(self, attrs):
        a = re.sub(r"\breturns\s*\(.*", "", attrs, flags=re.S)
        out = []
        for m in re.finditer(r"\b(\w+)\s*(\(([^()]*)\))?", a):
            if m.group(1) not in KEYWORDS:
                out.append((m.group(1), m.group(3) or ""))
        return out

    # ---- closures ---------------------------------------------------------

    def bodies(self, name):
        return [f["body"] for f in self.functions.get(name, [])]

    def closure(self, names, modifiers=True, depth=8):
        """Every body reachable from these functions through internal calls."""
        out, seen, todo = [], set(), [(n, 0) for n in names]
        while todo:
            n, d = todo.pop()
            if n in seen or d > depth:
                continue
            seen.add(n)
            texts = []
            for f in self.functions.get(n, []):
                texts.append(f["body"])
                if modifiers:
                    for mod, args in f["mods"]:
                        if mod in self.modifiers:
                            texts.append(self.modifiers[mod].replace("_;", ";") + " " + args)
            if n in self.modifiers and not self.functions.get(n):
                texts.append(self.modifiers[n])
            for t in texts:
                out.append(t)
                for c in calls(t):
                    if c in self.functions or c in self.modifiers:
                        todo.append((c, d + 1))
        return out

    def writes(self, texts):
        joined = "\n".join(texts)
        out = set()
        for v, info in self.vars.items():
            if info["fixed"]:
                continue
            e = re.escape(v)
            if re.search(
                r"(?<![\w.])" + e + r"(?:\s*\[[^\]]*\]|\s*\.\s*\w+)*\s*(?:[-+*/|&^]?=(?!=)|\+\+|--)"
                r"|\bdelete\s+" + e + r"\b|(?<![\w.])" + e + r"(?:\s*\[[^\]]*\])*\s*\.\s*(?:push|pop|add|remove|set)\s*\("
                r"|(?:\+\+|--)\s*" + e + r"\b",
                joined,
            ):
                out.add(v)
        return out

    def state(self, texts):
        return {w for t in texts for w in words(t) if w in self.vars}

    def metadata_state(self):
        """State that what tokenURI()/uri() returns depends on."""
        texts, seen, todo = [], set(), [n for n in METADATA_ENTRIES if n in self.functions]
        if not todo:
            return None
        while todo:
            n = todo.pop()
            if n in seen:
                continue
            seen.add(n)
            for b in self.bodies(n):
                t = unguard(b)
                texts.append(t)
                todo += [c for c in calls(t) if c in self.functions]
        return {v for v in self.state(texts) if not self.vars[v]["fixed"]}

    def transfer_gates(self):
        """State and external contracts that the transfer and approval path checks."""
        entries = [n for n in TRANSFER_ENTRIES if n in self.functions]
        path = self.closure(entries)
        conds = [c for t in path for c in conditions(t)]
        texts = list(conds)
        for c in conds:
            texts += self.closure([x for x in calls(c) if x in self.functions or x in self.modifiers])
        bookkeeping = self.writes(path) | self.writes(
            [t for n, f in self.abi.items() if f.get("stateMutability") not in ("view", "pure") and self.minting(n) for t in self.closure([n])]
        )
        gates = {v for v in self.state(texts) if v not in bookkeeping and not self.vars[v]["fixed"]}
        external = set()
        for t in texts:
            for m in re.finditer(r"(?<![\w.])(\w+)\s*(?:\)\s*)?\.\s*(\w+)\s*\(", t):
                if m.group(1) in self.vars and m.group(2) not in ("length", "code", "push", "pop", "contains", "get", "at", "toString"):
                    external.add(m.group(1))
            for m in re.finditer(r"\b\w+\s*\(\s*(\w+)\s*\)\s*\.\s*\w+\s*\(", t):
                if m.group(1) in self.vars:
                    external.add(m.group(1))
        # switches: boolean -> (value that restricts, whether it reverts outright)
        switches = {}
        for t in path + texts:
            for m in re.finditer(r"\bif\s*\(\s*(!?)\s*(\w+)\s*(?:\(\s*\))?\s*\)\s*\{", t):
                block = t[m.end() - 1 : match(t, m.end() - 1)]
                if re.fullmatch(r"\{\s*revert\b[^;]*;\s*\}", block):
                    switches[m.group(2)] = (not m.group(1), True)
                elif re.search(r"\brevert\b|\brequire\b|\.\s*\w+\s*\(", block):
                    switches.setdefault(m.group(2), (not m.group(1), False))
            for m in re.finditer(r"\bif\s*\(\s*(!?)\s*(\w+)\s*(?:\(\s*\))?\s*\)\s*revert\b", t):
                switches[m.group(2)] = (not m.group(1), True)
            for m in re.finditer(r"\brequire\s*\(\s*(!?)\s*(\w+)\s*(?:\(\s*\))?\s*[,)]", t):
                switches.setdefault(m.group(2), (bool(m.group(1)), True))
        out = {}
        for k, v in switches.items():
            g = k if k in self.abi and not self.abi[k].get("inputs") else self.getter(k) if k in gates else None
            if g and (self.abi[g].get("outputs") or [{}])[0].get("type") == "bool":
                out[g] = v
        return gates, external, out

    # ---- callers -----------------------------------------------------------

    def guards(self, name):
        """Who a public function lets in: [("address", expr) | ("role", expr) | ("list", var)]."""
        texts = []
        for f in self.functions.get(name, []):
            texts.append(f["body"])
            for mod, args in f["mods"]:
                if mod in self.modifiers:
                    texts.append(self.modifiers[mod])
        body = self.closure_text(texts)
        out = []
        ident = r"((?<![\w.])\w+(?:\s*\(\s*\))?)"
        for m in re.finditer(ident + r"\s*[!=]=\s*" + SENDER, body):
            out.append(self._principal(m.group(1)))
        for m in re.finditer(SENDER + r"\s*[!=]=\s*" + ident, body):
            out.append(self._principal(m.group(1)))
        for m in re.finditer(r"(?<![\w.!])(\w+)\s*\[\s*" + SENDER + r"\s*\](\s*==\s*1\b)?", body):
            t = self.vars.get(m.group(1), {}).get("type", "")
            if re.fullmatch(r"mapping\s*\(\s*address\s*=>\s*bool\s*\)", t) or m.group(2):
                out.append(("list", m.group(1)))
        for m in re.finditer(r"(?<![\w.])(\w+)\s*\[[^\]]+\](?:\s*\.\s*\w+)?\s*[!=]=\s*" + SENDER + r"|" + SENDER + r"\s*[!=]=\s*(\w+)\s*\[[^\]]+\]", body):
            v = m.group(1) or m.group(2)
            if v in self.vars:
                out.append(("mapped", v))
        for m in re.finditer(r"(?<![\w.])(\w+)\s*(?:\(\s*\)\s*)?(?:\)\s*)?\.\s*(\w+)\s*\(\s*" + SENDER + r"\s*\)", body):
            if m.group(1) in self.vars or m.group(1) in self.abi:
                out.append(("external", m.group(1) + "." + m.group(2)))
        roles = set()
        for m in re.finditer(r"\bhasRole\s*\(\s*([^,()]+(?:\(\s*\))?)\s*,\s*" + SENDER + r"\s*\)", body):
            roles.add(m.group(1).strip())
        for f in self.functions.get(name, []):
            for mod, args in f["mods"]:
                if mod == "onlyRole" and args.strip():
                    roles.add(args.strip())
        for m in re.finditer(r"\b_checkRole\s*\(\s*([^,()]+(?:\(\s*\))?)\s*\)", body):
            r = m.group(1).strip()
            if r != "role":
                roles.add(r)
        out += [("role", r) for r in roles]
        return [x for x in dict.fromkeys(out) if x]

    def closure_text(self, texts, depth=4):
        out, seen = list(texts), set()
        frontier = list(texts)
        for _ in range(depth):
            nxt = []
            for t in frontier:
                for c in calls(t):
                    if c in seen or c in TRANSFER_ENTRIES:
                        continue
                    seen.add(c)
                    for b in self.bodies(c) + ([self.modifiers[c]] if c in self.modifiers else []):
                        nxt.append(b)
            out += nxt
            frontier = nxt
        return "\n".join(out)

    def _principal(self, expr):
        n = re.sub(r"\s*\(\s*\)$", "", expr.strip())
        if n in KEYWORDS:
            return None
        call = expr.strip().endswith(")")
        if call and (n in self.abi or n in self.functions):
            return ("address", n)
        if n in self.vars and not self.vars[n]["type"].startswith("mapping") and "address" in self.vars[n]["type"]:
            return ("address", n)
        return None

    def getter(self, var):
        """A no-argument view in the ABI that returns this state variable."""
        if var in self.abi and not self.abi[var].get("inputs"):
            return var
        for n, fs in self.functions.items():
            if n in self.abi and not self.abi[n].get("inputs"):
                for f in fs:
                    if re.fullmatch(r"\s*return\s+" + re.escape(var) + r"\s*;\s*", f["body"]):
                        return n
        return None

    def role_id(self, expr):
        n = re.sub(r"\s*\(\s*\)$", "", expr)
        if n == "DEFAULT_ADMIN_ROLE" or re.fullmatch(r"0x0*", n):
            return "0" * 64
        init = self.consts.get(n, "")
        m = re.fullmatch(r"\s*keccak256\s*\(\s*(?:abi\.encodePacked\s*\(\s*)?\"(\d+)\"\s*\)?\s*\)\s*", init)
        if m:
            return keccak(self.literals[int(m.group(1))].encode()).hex()
        m = re.fullmatch(r"\s*(?:bytes32\s*\()?\s*0x([0-9a-fA-F]{1,64})\s*\)?\s*", init)
        if m:
            return m.group(1).rjust(64, "0")
        return None

    def address_const(self, var, depth=0):
        init = self.consts.get(var, "")
        m = re.search(r"0x[0-9a-fA-F]{40}\b", init)
        if m:
            return m.group(0).lower()
        m = re.fullmatch(r"\s*\w+\s*\(\s*(\w+)\s*\)\s*", init)
        if m and depth < 3:
            return self.address_const(m.group(1), depth + 1)
        return None

    def locks(self, name):
        """Boolean state that, when set one way, makes this function revert.
        Returns [(getter-or-var, value that blocks)]."""
        texts = []
        for f in self.functions.get(name, []):
            texts.append(f["body"])
            for mod, _ in f["mods"]:
                if mod in self.modifiers:
                    texts.append(self.modifiers[mod])
        body = self.closure_text(texts, depth=2)
        out = []
        for m in re.finditer(r"\brequire\s*\(\s*(!?)\s*(\w+)\s*(\(\s*\))?\s*(==\s*(true|false)\s*)?[,)]", body):
            v = m.group(2)
            # require(X) blocks when X is false; require(!X) and require(X == false) when it is true
            out.append((v, bool(m.group(1)) or m.group(5) == "false"))
        for m in re.finditer(r"\bif\s*\(\s*(!?)\s*(\w+)\s*(\(\s*\))?\s*\)\s*(?:\{\s*)?revert\b", body):
            out.append((m.group(2), not m.group(1)))
        res = []
        for v, when in out:
            g = v if v in self.abi and not self.abi[v].get("inputs") else self.getter(v) if v in self.vars else None
            if g and (self.abi[g].get("outputs") or [{}])[0].get("type") == "bool":
                res.append((g, when))
        return list(dict.fromkeys(res))

    def minting(self, name):
        return any(MINT.search(t) for t in self.closure([name]))

    def selector(self, name):
        fn = self.abi.get(name)
        if not fn:
            return None
        sig = name + "(" + ",".join(canon(i) for i in fn.get("inputs", [])) + ")"
        return "0x" + keccak(sig.encode()).hex()[:8]


def canon(i):
    t = i.get("type", "")
    if t.startswith("tuple"):
        return "(" + ",".join(canon(c) for c in i.get("components", [])) + ")" + t[5:]
    return t
