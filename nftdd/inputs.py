"""Unambiguous chain-1 asset references. Never search an arbitrary string for numbers."""

import re
from urllib.parse import parse_qs, urlsplit

ADDRESS = r"0x[0-9a-fA-F]{40}"
ID = r"(?:0x[0-9a-fA-F]{1,64}|[0-9]{1,78})"
ROUTES = {
    "opensea.io": r"/(?:assets|item)/ethereum/",
    "etherscan.io": r"/nft/",
    "blur.io": r"/eth/asset/",
    "looksrare.org": r"/collections/",
    "magiceden.io": r"/item-details/ethereum/",
    "zora.co": r"/collect/eth:",
}


def address(value):
    if (
        not isinstance(value, str)
        or not re.fullmatch(ADDRESS, value)
        or int(value, 16) == 0
    ):
        raise ValueError(
            "Enter a nonzero Ethereum address with exactly 40 hexadecimal digits."
        )
    return value.lower()


def parse_input(text):
    s = text.strip()
    m = re.fullmatch(f"({ADDRESS})(?:\\s+|\\s*[/#: ]\\s*)({ID})", s)
    if not m:
        u = urlsplit(s if "://" in s else "https://" + s)
        host = u.netloc.lower().removeprefix("www.")
        if u.scheme != "https" or host not in ROUTES:
            raise ValueError(
                "Use an Ethereum item link or a contract address followed by a whole token ID."
            )
        q = parse_qs(u.query, keep_blank_values=True)
        for k, v in q.items():
            if k.lower() in ("chainid", "chain", "network") and v not in (
                ["1"],
                ["ethereum"],
                ["eth"],
            ):
                raise ValueError("Only Ethereum mainnet is supported.")
            if k.lower() in (
                "id",
                "token",
                "tokenid",
                "token_id",
                "address",
                "contract",
            ):
                raise ValueError(
                    "Ambiguous item in link. Enter the address and ID separately."
                )
        path = u.path.removesuffix("/")
        if (
            host == "etherscan.io"
            and path.startswith("/token/")
            and len(q.get("a", [])) == 1
            and re.fullmatch("[0-9]{1,78}", q["a"][0])
        ):
            m = re.fullmatch(f"/token/({ADDRESS})/({ID})", path + "/" + q["a"][0])
        elif "a" not in q:
            m = re.fullmatch(ROUTES[host] + f"({ADDRESS})/({ID})", path)
    if not m:
        raise ValueError(
            "Expected an Ethereum item page with one contract and token ID. Check the chain and URL."
        )
    c, i = m.groups()
    n = int(i, 16 if i.startswith("0x") else 10)
    if n >= 2**256:
        raise ValueError("Token ID exceeds the unsigned 256-bit range.")
    return address(c), n
