"""Case studies, grouped by the risk category each one illustrates.

Each case replays offline from a saved archive in tests/. The captions describe
the documented incident; the light a case shows is whatever the replay gives.
limit=True marks a case where that light misses the documented incident
(recorded 2026-12-16; see notes/CASE_STUDY_RESEARCH.md).
Sources for every case are in notes/CASE_STUDY_RESEARCH.md.
"""

from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[1] / "tests"

MEEBITS = "0x7Bd29408f11D2bFC23c34f18275bBf23bB716Bc7"
BAYC = "0xBC4CA0EdA7647A8aB7C2061c2E118A18a936f13D"
OG = "0x368ad4a7a7f49b8fa8f34476be0fc4d04ce622f5"
ARTBLOCKS = "0xa7d8d9ef8D8Ce8992Df33D8b8CF4Aebabd5bD270"


def case(name, contract, token, archive, caption, limit=False):
    return dict(name=name, contract=contract, token=token, archive=archive, caption=caption, limit=limit)


# (key, title, one-line description, cases). Keys and titles follow present.ORDER.
CATEGORIES = [
    ("wash", "Trading anomalies", "Sales between wallets that are linked through their ETH, which can make a price look higher than any independent buyer paid.", [
        case("Meebit #13824", MEEBITS, 13824, "demos",
             "Three sales between linked wallets, the last at 14,700 WETH, during LooksRare's trading-reward program in 2022."),
        case("Bored Ape Kennel Club #8274", "0xba30e5f9bb24caa003e9f2f0497ad287fdf95623", 8274, "cases",
             "Traded back and forth between two wallets that also paid each other directly. A published example from Tošić et al. (2025)."),
        case("Loot #2157", "0xff9c1b15b16263c61d017ee9f65c50e4ae0113d7", 2157, "cases",
             "178 trades in one day at about 1 ETH, among wallet pairs with matching ENS names. From Chen et al. (2024)."),
        case("Meebit #16728", MEEBITS, 16728, "demos",
             "55 trades between the same two wallets."),
        case("OG:Crystal #895", OG, 895, "audit",
             "Low-priced trades between linked wallets, then a sale to an outside buyer. From Chen et al. (2024)."),
        case("OG:Crystal #5609", OG, 5609, "audit",
             "Two wallets accepting each other's offers. From Chen et al. (2024)."),
    ]),
    ("seller", "Holder screening", "Holders on the U.S. Treasury's OFAC sanctions list, including addresses linked to North Korea.", [
        case("Milady #602", "0x5af0d9827e0c53e4799bb226655a1de152a425a5", 602, "cases",
             "Held since March 2022 by the Lazarus Group address that received the Ronin bridge hack proceeds. OFAC listed it in April 2022."),
        case("Pasteurized Cheeze Wizard #4454", "0x0d8c864da1985525e0af0acbeef6562881827bd5", 4454, "cases",
             "Minted and still held by Roman Semenov, the Tornado Cash co-founder sanctioned in 2023 for laundering funds for Lazarus."),
        case("Stoned Ape Saturn Club #4949", "0x6dfcb04b7d2ab2069d9ba81ac643556429eb2d55", 4949, "cases",
             "Held by a Chatex address, among the first sanctioned wallets found holding NFTs (2021). OFAC removed it in 2024, so today's list no longer flags it.", limit=True),
    ]),
    ("title", "Theft", "NFTs taken without payment, by phishing or a drained wallet, and often resold within hours.", [
        case("Bored Ape #8398", BAYC, 8398, "demos",
             "Seth Green's ape, phished in May 2022 and resold. He later bought it back for 165 ETH."),
        case("Bored Ape #6416", BAYC, 6416, "cases",
             "One of eight apes taken from gallery owner Todd Kramer on 30 December 2021. OpenSea froze trading in them.", limit=True),
        case("Autoglyph #352", "0xd4e4078ca3495de5b1d4db434bebc5a986197782", 352, "audit",
             "Taken in Kevin Rose's January 2023 wallet drain through a signed listing, then sold in a bundle for 0.000975 ETH."),
        case("Cool Cat #434", "0x1a92f7381b9f03921564a437210bb9396471050c", 434, "audit",
             "Taken in a phishing transaction, then returned by the same wallet."),
        case("Azuki #2965", "0xed5af388653567af2f388e6224dc7c4b3241c544", 2965, "audit",
             "Taken in the February 2022 OpenSea phishing attack and resold within 12 minutes. The thief received it directly, so NFAX only asks for review.", limit=True),
    ]),
    ("authenticity", "Authenticity", "Copies and look-alike collections that borrow a famous name.", [
        case("RR/BAYC #1", "0x2EE6AF0dFf3A1CE3F7E3414C52c48fd50d73691e", 1, "demos",
             "A copy collection named exactly “Bored Ape Yacht Club”. Yuga Labs won its trademark case against the creators in 2023."),
        case("Mutant Ape Planet #1", "0xb706bc51630c550fc637aacbc95d600b06ff4c97", 1, "cases",
             "Named to resemble Mutant Ape Yacht Club. Its creator pleaded guilty to wire fraud in 2023.", limit=True),
        case("CryptoPhunks V2 #1", "0xf07468ead8cf26c752c676e43c814fee9c8cf402", 1, "cases",
             "Mirror images of CryptoPunks, removed from OpenSea after a copyright notice.", limit=True),
        case("MetaBirkins #1", "0x566b73997f96c1076f7cf9e2c4576bd08b1a3750", 1, "cases",
             "Hermès won the first NFT trademark jury verdict against it in 2023. It copies a physical brand, which a comparison with NFT collections cannot see.", limit=True),
        case("Azuki Elementals #4057", "0xb6a37b5d14d502c3ab0ae6f3a0e058bc9517786e", 4057, "audit",
             "For comparison: the name resembles Azuki, and it is Azuki's own collection."),
    ]),
    ("history", "Provenance", "Ownership records with a history worth reading: auctions, bankruptcies and sales settled off the blockchain.", [
        case("Ringers #879", ARTBLOCKS, 13000879, "cases",
             "“The Goose”, bought by Three Arrows Capital's fund in 2021 and sold by its liquidators at Sotheby's in 2023 for $6.2M."),
        case("Beeple, Everydays: The First 5000 Days", "0x2a46f2ffd99e19a89476e2f62270e0a35bbf0756", 40913, "cases",
             "Sold at Christie's for $69.3M in March 2021. The payment was settled off the blockchain, so the record shows a transfer with no price.", limit=True),
        case("Noun #500", "0x9c8ff314c9bc7f6e59a9d9225fb22946427edc03", 500, "audit",
             "A reward to the Nouns founders, moved without any sale."),
    ]),
    ("contract", "Contract controls", "Creators who used their control of a contract to change the artwork or restrict trading.", [
        case("Goblintown #1", "0xbce3781ae7ca1a5e050bd9c4c77369867ebc307e", 1, "cases",
             "In 2023 the team blocked trading on OpenSea and Blur and rewrote every token's metadata. It now reads “In Memoriam. DO NOT BUY.”", limit=True),
        case("Raccoon Secret Society #1", "0x020bb206cd689d6981182579da490d5f4ceb4c46", 1, "cases",
             "The owner replaced every image with a pile of bones, to show how easily changeable metadata can be changed.", limit=True),
        case("Sewer Pass #17901", "0x764aeebcf425d56800ef2c84f2578689415a2daa", 17901, "cases",
             "Yuga Labs' contract blocked Blur, LooksRare and other marketplaces from moving it, to enforce royalties.", limit=True),
    ]),
    ("permanence", "Media storage", "Artwork and metadata kept on servers that can go offline.", [
        case("MekaApes Game #1", "0xc71a726d390bf02b4af8920c0820970310d0f367", 1, "cases",
             "The metadata lives in an Amazon S3 bucket that no longer exists. A live run marks it red; the saved replay cannot store a missing file, so it shows Not checked.", limit=True),
        case("CloneX #1", "0x49cf6f5d44e70224e2e23fdcdd2c053f30ada28b", 1, "cases",
             "Images went blank in April 2025 while RTFKT moved them off its servers. The files are now on Arweave.", limit=True),
    ]),
    ("none", "Control sample", "NFTs with no documented incident, for comparison with the cases above.", [
        case("Bored Ape #1", BAYC, 1, "demos", "Minted and held by one wallet."),
        case("Fidenza #1", ARTBLOCKS, 78000001, "demos", "An Art Blocks work with ordinary sales."),
    ]),
]

# Each reference NFT's artwork, as OpenSea serves it (recorded 2026-12-16), so the
# home page shows the pictures without reading any saved data.
IMAGES = {
    'Meebit #13824': 'https://i2c.seadn.io/ethereum/0x7bd29408f11d2bfc23c34f18275bbf23bb716bc7/11377b83cf1e8e7fbbe57d150f66ac/f411377b83cf1e8e7fbbe57d150f66ac.png',
    'Bored Ape Kennel Club #8274': 'https://i2c.seadn.io/ape_chain/0xba30e5f9bb24caa003e9f2f0497ad287fdf95623/c857298d01b92e976d8a5ad6005013/2dc857298d01b92e976d8a5ad6005013.png',
    'Loot #2157': 'https://raw2.seadn.io/ethereum/0xff9c1b15b16263c61d017ee9f65c50e4ae0113d7/34f9067ecda32bcb3f54bae5eccf50/5734f9067ecda32bcb3f54bae5eccf50.svg',
    'Meebit #16728': 'https://i2c.seadn.io/ethereum/0x7bd29408f11d2bfc23c34f18275bbf23bb716bc7/ece1835d1ef0e46ffa9f0ef97daf56/53ece1835d1ef0e46ffa9f0ef97daf56.png',
    'OG:Crystal #895': 'https://i2c.seadn.io/ethereum/0x368ad4a7a7f49b8fa8f34476be0fc4d04ce622f5/6bd51815c807c9a7d6b6d21834f63986.png',
    'OG:Crystal #5609': 'https://i2c.seadn.io/ethereum/0x368ad4a7a7f49b8fa8f34476be0fc4d04ce622f5/8009ba88071eed2347e04fe32588c73e.png',
    'Milady #602': 'https://i2c.seadn.io/ethereum/0x5af0d9827e0c53e4799bb226655a1de152a425a5/0a942846777be93a3261ff4b77fbb2/990a942846777be93a3261ff4b77fbb2.png',
    'Pasteurized Cheeze Wizard #4454': 'https://raw2.seadn.io/ethereum/0x0d8c864da1985525e0af0acbeef6562881827bd5/c212475d4aa77d1e3f2ef4043da0d2b4.svg',
    'Stoned Ape Saturn Club #4949': 'https://i2c.seadn.io/ethereum/0x6dfcb04b7d2ab2069d9ba81ac643556429eb2d55/f7cdce2bf157cb9e9b15a287592a69c7.jpeg',
    'Bored Ape #8398': 'https://i2c.seadn.io/ethereum/0xbc4ca0eda7647a8ab7c2061c2e118a18a936f13d/8ee12eae8469d98003432733e497f1/6f8ee12eae8469d98003432733e497f1.png',
    'Bored Ape #6416': 'https://i2c.seadn.io/ethereum/0xbc4ca0eda7647a8ab7c2061c2e118a18a936f13d/8093330eeb1a075be87f5a5784efa3/758093330eeb1a075be87f5a5784efa3.png',
    'Autoglyph #352': 'https://raw2.seadn.io/ethereum/0xd4e4078ca3495de5b1d4db434bebc5a986197782/266bd0117933b712e741a4b7fa3e2737.svg',
    'Cool Cat #434': 'https://i2c.seadn.io/ethereum/0x1a92f7381b9f03921564a437210bb9396471050c/401f66f1f833c6b60487e3a44919c218.png',
    'Azuki #2965': 'https://i2c.seadn.io/base/0x6c7726dcbee2ba4aa240f880ac28dd3230b6cb76/f56874966e2f342b7b4c77a113f848/a1f56874966e2f342b7b4c77a113f848.png',
    'RR/BAYC #1': 'https://i2c.seadn.io/ethereum/0x3e12cc8cff71930ae09bc659b409c3130de47bb1/bd5baed4e0e7346e5c41c4c4e9bc59ac.jpeg',
    'Mutant Ape Planet #1': 'https://i2c.seadn.io/ethereum/0xb706bc51630c550fc637aacbc95d600b06ff4c97/84f07e89dc26c02eb92c04f6a2422141.png',
    'CryptoPhunks V2 #1': 'https://i2c.seadn.io/base/0x61c37eab9befa4051aaeb7e722b839347e2b3b32/e2d59398f1f5e349c495b4e00618d332.png',
    'MetaBirkins #1': 'https://i2c.seadn.io/ethereum/0x566b73997f96c1076f7cf9e2c4576bd08b1a3750/15f7bb91643d2651f1b5a1799ec62cf8.png',
    'Azuki Elementals #4057': 'https://i2c.seadn.io/ethereum/0xb6a37b5d14d502c3ab0ae6f3a0e058bc9517786e/2f39e239ab5cc5384f3568a1e179a0/1c2f39e239ab5cc5384f3568a1e179a0.png',
    'Ringers #879': 'https://i2c.seadn.io/ethereum/0xa7d8d9ef8d8ce8992df33d8b8cf4aebabd5bd270/9529866842f1fcc986649fc20ca65d/b19529866842f1fcc986649fc20ca65d.png',
    'Beeple, Everydays: The First 5000 Days': 'https://i2c.seadn.io/ethereum/0x2a46f2ffd99e19a89476e2f62270e0a35bbf0756/80e799bb6eed220fd0badc11eb2651/3080e799bb6eed220fd0badc11eb2651.jpeg',
    'Noun #500': 'https://raw2.seadn.io/ethereum/0x9c8ff314c9bc7f6e59a9d9225fb22946427edc03/210155d8d082ddd0f7f971782d41fc15.svg',
    'Goblintown #1': 'https://raw2.seadn.io/ethereum/0xbce3781ae7ca1a5e050bd9c4c77369867ebc307e/cb8bd5c23b4cf0aabcad46a519a542/76cb8bd5c23b4cf0aabcad46a519a542.mp4',
    'Raccoon Secret Society #1': 'https://i2c.seadn.io/ethereum/0x020bb206cd689d6981182579da490d5f4ceb4c46/0924a9f0a69803a0399898c1986f179c.png',
    'Sewer Pass #17901': 'https://i2c.seadn.io/ethereum/0x764aeebcf425d56800ef2c84f2578689415a2daa/cc2897fff82de3a20d11d22c4440bc3e.png',
    'MekaApes Game #1': 'https://i2c.seadn.io/ethereum/0xc71a726d390bf02b4af8920c0820970310d0f367/ebd11ae92fccc5fe5793b166aeafa9ea.png',
    'CloneX #1': 'https://i2c.seadn.io/ethereum/0x49cf6f5d44e70224e2e23fdcdd2c053f30ada28b/48edfe0111f0c3a8aa66bc5c05c8b8/ba48edfe0111f0c3a8aa66bc5c05c8b8.png',
    'Bored Ape #1': 'https://i2c.seadn.io/ethereum/0xbc4ca0eda7647a8ab7c2061c2e118a18a936f13d/399ac6f35935d93930b68fa64cd307/5d399ac6f35935d93930b68fa64cd307.png',
    'Fidenza #1': 'https://i2c.seadn.io/ethereum/0xa7d8d9ef8d8ce8992df33d8b8cf4aebabd5bd270/e19647b00a1f272d52e5bf592a5950/aae19647b00a1f272d52e5bf592a5950.png',
}

CASES = {c["name"]: (c["contract"], c["token"], c["archive"]) for _, _, _, cases in CATEGORIES for c in cases}
CATEGORY = {c["name"]: key for key, _, _, cases in CATEGORIES for c in cases}


def demo(name, **kw):
    from .report import build

    c, t, archive = CASES[name]
    return build(c, t, archive=FIXTURES / (archive + ".zip"), **kw)
