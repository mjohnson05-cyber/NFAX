"""Interactive report reader and scan controls."""

import hmac
import json
from hashlib import sha256
from html import escape as esc
from pathlib import Path
import streamlit as st
from nftdd.models import compare
from nftdd.report import build, parse_input
from nftdd.demos import CASES, CATEGORIES, IMAGES
from nftdd.visual import document

ROOT = Path(__file__).resolve().parent
NFAX_WORDMARK = "<i></i>NFAX"
st.set_page_config(page_title="NFAX · NFT history report", page_icon="◉", layout="wide")
st.html("""<style>
.nfaxlogo,.nfaxlogo:hover{color:#f5f5f7!important;text-decoration:none!important}
.nfaxlogo{display:flex;align-items:center;gap:8px;font:italic 800 21px/40px -apple-system,BlinkMacSystemFont,"SF Pro Display",system-ui,sans-serif;letter-spacing:-.04em}
.nfaxlogo i{width:5px;height:16px;background:#0a84ff;box-shadow:-4px 0 rgba(10,132,255,.45);transform:skew(-17deg);margin-left:4px}
</style>""")

try:
    password = st.secrets.get("NFAX_PASSWORD")
except FileNotFoundError:
    password = None
if not isinstance(password, str) or not password:
    st.error("NFAX access has not been configured.")
    st.stop()

password_digest = sha256(password.encode()).digest()
if st.session_state.get("nfax_access") != password_digest:
    st.html("""<style>
[data-testid="stMainBlockContainer"]:has(.st-key-nfax-lock){
    box-sizing:border-box;min-height:100dvh;display:flex;flex-direction:column;
    justify-content:center;padding-block:1.5rem;
}
</style>""")
    with st.container(key="nfax-lock", horizontal_alignment="center"):
        st.html(f'<h1 class="nfaxlogo">{NFAX_WORDMARK}</h1>', width="content")
        with st.form("nfax_access_form", clear_on_submit=True, width=420):
            entered = st.text_input("Access password", type="password")
            submitted = st.form_submit_button("Open NFAX", type="primary")
        if submitted:
            if hmac.compare_digest(sha256(entered.encode()).digest(), password_digest):
                st.session_state["nfax_access"] = password_digest
                st.rerun()
            st.error("Incorrect password.")
    st.stop()

# Fill the screen: above 1400 px wide the page column scales up in 100 px steps,
# so it keeps the same proportions on a laptop, a large monitor or a projector.
# (Streamlit strips scripts from page HTML, so this is CSS only; the report
# inside the column scales with it.)
FILL = "".join(f"@media(min-width:{w}px){{[data-testid=stMainBlockContainer]{{zoom:{w / 1250:.3f}}}}}" for w in range(1400, 4001, 100))
st.html("""<style>
[data-testid="stHeader"]{background:transparent;height:0}
[data-testid="stMainBlockContainer"]{padding:1.2rem 28px 3rem;max-width:1136px}
[data-testid="stVerticalBlock"]{gap:.8rem}
.stApp{-webkit-font-smoothing:antialiased}
.hero{padding:24px 0 10px}
.hero h1{font:700 56px/1.05 -apple-system,BlinkMacSystemFont,"SF Pro Display",system-ui,sans-serif;letter-spacing:-.04em;margin:0 0 14px;padding:0}
.hero p{font-size:22px;line-height:1.36;letter-spacing:-.022em;color:#a1a1a6;margin:0;max-width:34em}
.fine{font-size:13px;color:#6e6e73;letter-spacing:-.005em}
[data-testid="stTextInputRootElement"]{border-radius:14px}
[data-testid="stTextInput"] input{font-size:17px;padding:14px 16px;letter-spacing:-.02em}
[data-testid="stBaseButton-primary"]{min-height:50px;font-weight:600;letter-spacing:-.01em}
[data-testid="stPopover"]{display:flex;justify-content:flex-end}
[data-testid="stExpander"] details{border-radius:14px}
@media(max-width:640px){.hero{padding-top:8px}.hero h1{font-size:40px}.hero p{font-size:19px}}
.cs{padding:56px 0 2px}
.cs h2{font:700 34px/1.12 -apple-system,BlinkMacSystemFont,"SF Pro Display",system-ui,sans-serif;letter-spacing:-.035em;margin:0 0 8px;padding:0}
.cs p{font-size:17px;line-height:1.47;letter-spacing:-.022em;color:#a1a1a6;margin:0;max-width:40em}
.st-key-cat [data-testid="stButtonGroup"]{gap:8px}
.st-key-cat button{min-height:36px;padding:0 16px;border-color:transparent;background:#1c1c1e;color:#a1a1a6;transition:background .2s,color .2s}
.st-key-cat button:hover{background:#2c2c2e;color:#f5f5f7}
.st-key-cat button p{font-size:15px;font-weight:500;letter-spacing:-.012em}
.st-key-cat button[aria-checked="true"],.st-key-cat button[aria-checked="true"]:hover{background:#f5f5f7!important;color:#000!important;border-color:transparent!important}
.st-key-cat button[aria-checked="true"] p{color:#000!important}
.group h3{font:600 21px/1.25 -apple-system,BlinkMacSystemFont,"SF Pro Display",system-ui,sans-serif;letter-spacing:-.025em;margin:26px 0 2px;padding:0;color:#f5f5f7}
[role="dialog"] .case .art{width:62%;margin:0 auto 6px}
.ask{text-align:center}
.ask h3{font:600 20px/1.3 -apple-system,BlinkMacSystemFont,"SF Pro Display",system-ui,sans-serif;letter-spacing:-.025em;margin:4px 0 4px;padding:0}
.ask p{font-size:13px;color:#6e6e73;margin:0;word-break:break-all}
.blurb{font-size:15px;line-height:1.45;letter-spacing:-.012em;color:#6e6e73;margin:-2px 0 6px;max-width:46em}
[class*="st-key-card-"]{position:relative;gap:0}
[class*="st-key-card-"] .art{transition:transform .3s ease,filter .3s ease}
[class*="st-key-card-"]:hover .art{transform:scale(1.025);filter:brightness(1.08)}
[class*="st-key-card-"]:has(button:focus-visible) .art{outline:2px solid #0a84ff;outline-offset:3px}
[class*="st-key-open-"]{position:absolute!important;inset:0;z-index:3;margin:0}
[class*="st-key-open-"] div,[class*="st-key-open-"] button{width:100%;height:100%}
[class*="st-key-open-"] button{opacity:0;cursor:pointer}
.case .art video{width:100%;height:100%;object-fit:cover;display:block}
.case .art{aspect-ratio:1;overflow:hidden;border-radius:18px;box-shadow:inset 0 0 0 1px rgba(255,255,255,.08);background:#1c1c1e center/cover no-repeat;display:flex;align-items:center;justify-content:center;font:700 40px/1 -apple-system,system-ui,sans-serif;color:#48484a}
.case h3{font:500 15px/1.35 -apple-system,BlinkMacSystemFont,"SF Pro Text",system-ui,sans-serif;letter-spacing:-.012em;margin:12px 2px 4px;padding:0;color:#f5f5f7;text-align:center}
.st-key-back button{padding-left:0}
.st-key-back button p{font-size:15px;color:#2997ff}
""" + FILL + "</style>")


def art(name):
    """The NFT's artwork for a card: a picture, or a silent looping video when the
    artwork is a video (Goblintown); the first letter of its name if there is none."""
    image = IMAGES.get(name, "")
    if image.endswith(".mp4"):
        return f'<div class="art"><video src="{esc(image)}" autoplay muted loop playsinline></video></div>'
    if image:
        return f'<div class="art" style="background-image:url(&quot;{esc(image)}&quot;)"></div>'
    return f'<div class="art">{esc(name[0])}</div>'


def chose(name):
    st.session_state["ask"] = name


@st.dialog("Run a report?", width="small")
def confirm(name):
    c, t = CASES[name]
    st.html(f'<div class="case">{art(name)}</div>')
    st.html(f'<div class="ask"><h3>{esc(name)}</h3><p><code>{esc(c)}</code> · token {t}</p></div>')
    a, b = st.columns(2)
    if a.button("Cancel", width="stretch"):
        st.rerun()
    if b.button("Run report", type="primary", width="stretch"):
        st.session_state["pending"] = {"nft": f"{c} {t}", "network": "Live"}
        st.session_state["go"] = True
        st.session_state.pop("result", None)
        st.rerun()


def home():
    st.session_state["nft"] = ""
    st.session_state.pop("result", None)


def keep():
    # a category stays chosen: clicking the active one again does not clear it
    if st.session_state.get("cat") is None:
        st.session_state["cat"] = st.session_state.get("cat_last", "All")
    st.session_state["cat_last"] = st.session_state["cat"]


st.session_state.update(st.session_state.pop("pending", {}))
result = st.session_state.get("result")
with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center", wrap=False):
    st.html(f'<a class="nfaxlogo" href="/" aria-label="NFAX home">{NFAX_WORDMARK}</a>', width="content")
    back = st.empty()
if not result:
    st.html('<div class="hero"><h1>Due diligence<br>for Ethereum NFTs.</h1>'
            "<p>A report on one NFT's ownership, sales and smart contract, built from public blockchain records. "
            "It covers seven risk categories: provenance, trading anomalies, theft, authenticity, "
            "contract controls, media storage and sanctions.</p></div>")

field, go = st.columns([5, 1], vertical_alignment="bottom")
user = field.text_input(
    "Ethereum NFT",
    key="nft",
    label_visibility="collapsed",
    placeholder="Paste an OpenSea or Etherscan link, or a contract address and token ID",
)
run = go.button("Run report", type="primary", width="stretch")
with st.expander("Options"):
    a, b = st.columns(2)
    seller = a.text_input("Seller address", placeholder="0x…")
    reference = b.text_input("Expected collection contract", placeholder="0x…")
    ask = a.text_input("Asking price", placeholder="2.5 ETH")
    network = b.segmented_control("Data", ["Live", "Offline cache"], default="Live", key="network") or "Live"
    deep = st.toggle(
        "Read every wallet's full history",
        key="deep",
        help="The search widens on its own when the first pass finds a risk indicator. Turn this on to widen it anyway. It takes several minutes.",
    )

signature = (network, user, seller, reference, ask, deep)
if st.session_state.get("signature") != signature:
    st.session_state.pop("result", None)
# one slot for everything below the search bar: the loading panel replaces the
# home page (or the old report) in place, instead of drawing above it while the
# stale page stays on screen, dimmed, until the scan ends
body = st.empty()
if run | st.session_state.pop("go", False):
    st.session_state.pop("result", None)
    from nftdd.loading import Panel

    slot = body
    status = Panel(slot)
    try:
        target = parse_input(user)
        built = build(
            *target,
            offline=network == "Offline cache",
            deep=deep,
            offer=dict(seller=seller, reference=reference, ask=ask),
            progress=status,
        )
        status.finish()
        st.session_state.update(result=built.export(), signature=signature)
    except ValueError as e:
        st.error(str(e))
    except Exception as e:
        st.error(f"The scan stopped ({type(e).__name__}). Run it again to reuse what was already read.")
    finally:
        slot.empty()

out = st.session_state.get("result")
if not out:
    with body.container():
        st.html('<div class="fine">Ethereum mainnet only. Read-only: NFAX never connects to a wallet.</div>')
        st.html('<div style="height:28px"></div>')
        st.iframe((ROOT / "nftdd" / "intro.html").read_text(), height="content")
        st.html('<div class="cs"><h2>Reference NFTs</h2><p>NFTs with a documented incident in each risk category, '
                "and a control sample. Select one to run a new report on it.</p></div>")
        titles = ["All"] + [title for _, title, _, _ in CATEGORIES]
        st.session_state.setdefault("cat", titles[0])
        chosen = st.pills("Risk category", titles, key="cat", on_change=keep, label_visibility="collapsed") or titles[0]
        shown = CATEGORIES if chosen == "All" else [c for c in CATEGORIES if c[1] == chosen]
        for key, title, blurb, cases in shown:
            if chosen == "All":
                st.html(f'<div class="group"><h3>{esc(title)}</h3></div>')
            else:
                st.html(f'<div class="blurb">{esc(blurb)}</div>')
            for row in range(0, len(cases), 4):
                for i, (col, c) in enumerate(zip(st.columns(4), cases[row:row + 4]), row):
                    with col.container(key=f"card-{key}-{i}"):
                        st.html(f'<div class="case">{art(c["name"])}<h3>{esc(c["name"])}</h3></div>')
                        st.button(f"Open {c['name']}", key=f"open-{key}-{i}", on_click=chose, args=(c["name"],), width="stretch")
        asked = st.session_state.pop("ask", None)
        if asked:
            confirm(asked)
else:
    with body.container():
        back.button("‹ Home", key="back", type="tertiary", on_click=home)
        name = f"{out['contract']} #{out['token_id']}"
        html = document({name: out})
        st.iframe(
            html.replace("<body>", "<body data-embedded>", 1),
            height="content",
            alt="NFAX report with interactive wallet map and evidence",
        )
        with st.expander("Export or compare"):
            a, b, c = st.columns(3)
            prefix = f"nfax-{out['contract'][:10]}-{out['token_id']}"
            a.download_button(
                "Report (HTML)", html, prefix + ".html", "text/html", width="stretch"
            )
            b.download_button(
                "Data (JSON)",
                json.dumps(out, indent=2),
                prefix + ".json",
                "application/json",
                width="stretch",
            )
            from nftdd.models import Report, Move
            from dataclasses import fields

            keys = {f.name for f in fields(Move)}
            typed = Report(
                out["contract"],
                int(out["token_id"]),
                moves=[
                    Move(**{k: v for k, v in m.items() if k in keys})
                    for m in out["movements"]
                ],
            )
            c.download_button(
                "Transfers (CSV)", typed.csv(), prefix + ".csv", "text/csv", width="stretch"
            )
            old = st.file_uploader(
                "Compare with an earlier JSON report for this NFT", type="json"
            )
            if old:
                try:
                    st.json(compare(json.loads(old.getvalue()), out))
                except (ValueError, KeyError, TypeError, AttributeError):
                    st.error("Use an NFAX JSON report for this exact NFT.")
