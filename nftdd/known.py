"""Local Ethereum address references. verify_known.py checks syntax only.
Names are leads for manual confirmation. See the evidence scope in each check.
"""

MARKETPLACES = {
    "0x7be8076f4ea4a4ad08075c2508e481d6c946d12b": "OpenSea (Wyvern v1)",
    "0x7f268357a8c2552623316e2562d90e642bb538e5": "OpenSea (Wyvern v2)",
    "0x00000000006c3852cbef3e08e8df289169ede581": "OpenSea (Seaport 1.1)",
    "0x00000000000006c7676171937c444f6bde3d6282": "OpenSea (Seaport 1.2)",
    "0x00000000000001ad428e4906ae43d8f9852d0dd6": "OpenSea (Seaport 1.4)",
    "0x00000000000000adc04c56bf30ac9d3c0aaf14dc": "OpenSea (Seaport 1.5)",
    "0x0000000000000068f116a894984e2db1123eb395": "OpenSea (Seaport 1.6)",
    "0x59728544b08ab483533076417fbbb2fd0b17ce3a": "LooksRare (v1)",
    "0x0000000000e655fae4d56241588680f86e3b2377": "LooksRare (v2)",
    "0x000000000000ad05ccc4f10045630fb830b95127": "Blur",
    "0xb2ecfe4e4d61f8790bbb9de2d1259b9e2410cea5": "Blur (v2)",
    "0x39da41747a83aee658334415666f3ef92dd0d541": "Blur (aggregator)",
    "0x74312363e45dcaba76c59ec49a7aa8a65a67eed3": "X2Y2",
    "0x29469395eaf6f95920e59f858042f0e28d98a20b": "Blur Blend (lending)",
    "0x83c8f28c26bf6aaca652df1dbbe0e1b56f8baba2": "Gem (aggregator)",
    "0x00000000005228b791a99a61f36a130d50600106": "LooksRare (aggregator)",
}

FAMOUS = {
    "0xbc4ca0eda7647a8ab7c2061c2e118a18a936f13d": "Bored Ape Yacht Club",
    "0x60e4d786628fea6478f785a6d7e704777c86a7c6": "Mutant Ape Yacht Club",
    "0xba30e5f9bb24caa003e9f2f0497ad287fdf95623": "Bored Ape Kennel Club",
    "0xed5af388653567af2f388e6224dc7c4b3241c544": "Azuki",
    "0x8a90cab2b38dba80c64b7734e58ee1db38b8992e": "Doodles",
    "0x49cf6f5d44e70224e2e23fdcdd2c053f30ada28b": "CloneX",
    "0x23581767a106ae21c074b2276d25e5c3e136a68b": "Moonbirds",
    "0xbd3531da5cf5857e7cfaa92426877b022e612cf8": "Pudgy Penguins",
    "0x524cab2ec69124574082676e6f654a18df49a048": "Lil Pudgys",
    "0x7bd29408f11d2bfc23c34f18275bbf23bb716bc7": "Meebits",
    "0x34d85c9cdeb23fa97cb08333b511ac86e1c4e258": "Otherdeed for Otherside",
    "0x1a92f7381b9f03921564a437210bb9396471050c": "Cool Cats",
    "0xe785e82358879f061bc3dcac6f0444462d4b5330": "World of Women",
    "0x5af0d9827e0c53e4799bb226655a1de152a425a5": "Milady Maker",
    "0x8821bee2ba0df28761afff119d66390d594cd280": "DeGods",
    "0xb7f7f6c52f2e2fdb1963eab30438024864c313f6": "Wrapped CryptoPunks",
    "0xb47e3cd837ddf8e4c57f05d70ab865de6e193bbb": "CryptoPunks",
    "0xa7d8d9ef8d8ce8992df33d8b8cf4aebabd5bd270": "Art Blocks",
    "0x059edd72cd353df5106d2b9cc5ab83a52287ac3a": "Art Blocks (legacy)",
    "0xd4e4078ca3495de5b1d4db434bebc5a986197782": "Autoglyphs",
}

# Tornado Cash ETH pools (withdrawals arrive as internal transactions from these contracts).
MIXERS = {
    "0x12d66f87a04a9e220743712ce6d9bb1b5616b8fc": "Tornado Cash 0.1 ETH pool",
    "0x47ce0c6ed5b0ce3d3a51fdb1c52dc66a7c3c2936": "Tornado Cash 1 ETH pool",
    "0x910cbd523d972eb0a6f4cae4618ad62622b39dbf": "Tornado Cash 10 ETH pool",
    "0xa160cdab225685da1d56aa342ad8841c3b53f291": "Tornado Cash 100 ETH pool",
}


# Ethereum-format addresses on the OFAC SDN list, with the listed entity and
# sanctions programs. Context for an oracle match only; the oracle decides.
import json as _json
from pathlib import Path as _Path

_SDN = _json.loads((_Path(__file__).with_name("ofac.json")).read_text())
SDN = _SDN["addresses"]
SDN_SOURCE = _SDN["source"]
PROGRAMS = {
    "CYBER2": "malicious cyber activity", "CYBER3": "malicious cyber activity", "CYBER4": "malicious cyber activity",
    "DPRK2": "North Korea", "DPRK3": "North Korea", "DPRK4": "North Korea",
    "ELECTION-EO13848": "election interference", "HRIT-IR": "Iran human-rights abuses",
    "IFSR": "Iran financial sanctions", "ILLICIT-DRUGS-EO14059": "illicit drug trade",
    "IRGC": "Iran Revolutionary Guard Corps", "NPWMD": "weapons-of-mass-destruction proliferation",
    "RUSSIA-EO14024": "Russia (harmful foreign activities)", "SDGT": "terrorism",
}


def sdn(address):
    """'Entity · programs' for a listed address, or ''."""
    e = SDN.get((address or "").lower())
    if not e:
        return ""
    progs = ", ".join(dict.fromkeys(PROGRAMS.get(p, p) for p in e["programs"]))
    kind = e['type'] if e['type'] not in ('-0-', '') else 'entity'
    return f"{e['name']} ({kind}) · OFAC programs: {progs} · SDN entry {e['ent']}"


# Centralized-exchange addresses (Dune spellbook's open list). Used by the deep
# scan only: as places a funding trail ends, never as links between wallets.
_CEX = _json.loads((_Path(__file__).with_name("cex.json")).read_text())
CEX = _CEX["addresses"]
CEX_SOURCE = _CEX["source"]
