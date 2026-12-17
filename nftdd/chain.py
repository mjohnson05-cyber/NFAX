import re

from eth_abi import decode
from eth_hash.auto import keccak

from .data import DataError

ZERO = "0x" + "0" * 40
DEAD = "0x" + "0" * 36 + "dead"


def topic(sig):
    return "0x" + keccak(sig.encode()).hex()


TRANSFER_TOPIC = topic("Transfer(address,address,uint256)")
SINGLE = topic("TransferSingle(address,address,address,uint256,uint256)")
BATCH = topic("TransferBatch(address,address,address,uint256[],uint256[])")
ORACLE = "0x40C57923924B5c5c5455c48D93317139ADDaC8fb"


def u256(x):
    return f"{x:064x}"


def word(a):
    return a[2:].lower().zfill(64)


def addr(t):
    if not re.fullmatch("0x0{24}[0-9a-fA-F]{40}", t):
        raise DataError("Invalid address word")
    return "0x" + t[-40:].lower()


def num(n):
    return (
        int(n or "0", 16)
        if isinstance(n, str) and n.startswith("0x") and n != "0x"
        else int(n or 0)
        if n != "0x"
        else 0
    )


def unpack(types, s):
    if not isinstance(s, str) or not s.startswith("0x") or len(s) > 8000000:
        raise DataError("Malformed ABI response")
    return decode(types, bytes.fromhex(s[2:]))


def decode_bool(raw):
    if raw not in ("0x" + u256(0), "0x" + u256(1)):
        raise DataError("Invalid boolean")
    return raw.endswith("1")


def call(run, c, sig, args="", typ="string", mutable=True, tag="latest"):
    data = topic(sig)[:10] + args
    raw = run.es(
        module="proxy", action="eth_call", to=c, data=data, tag=tag, mutable=mutable
    )
    if not raw or raw == "0x":
        raise DataError("No contract response")
    if typ == "bool":
        return decode_bool(raw)
    if typ == "address":
        return addr(raw)
    if typ == "uint256" and len(raw) != 66:
        raise DataError("Invalid number")
    if typ == "string" and (len(raw) < 130 or raw[2:66] != u256(32)):
        raise DataError("Invalid string")
    return unpack([typ], raw)[0]


def standard(run, c):
    errors = []
    for name, i in [("ERC721", "80ac58cd"), ("ERC1155", "d9b67a26")]:
        try:
            if call(run, c, "supportsInterface(bytes4)", i.ljust(64, "0"), "bool"):
                return name
        except Exception as e:
            errors.append(e)
    if errors:
        raise errors[0]
    return "Legacy or unsupported"


def role(run, a, tag="latest"):
    if a == ZERO:
        return "Mint or burn"
    code = run.es(
        module="proxy",
        action="eth_getCode",
        address=a,
        tag=tag,
        mutable=tag == "latest",
    )
    if code == "0x":
        return "No code"
    if not isinstance(code, str) or not re.fullmatch(r"0x(?:[0-9a-fA-F]{2})+", code):
        raise DataError("Address code unavailable")
    if code.startswith("0xef0100") and len(code) == 48:
        return "Delegated"
    return "Contract"


def sanctioned(run, a):
    return call(run, ORACLE, "isSanctioned(address)", word(a), "bool")
