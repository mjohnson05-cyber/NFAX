"""The live panel shown while a report is built: a ring of the NFT's wallets
that lights up as they are read, the stages with ticks, running counters, and
a feed of what the scan finds as it finds it. Pure HTML and CSS (Streamlit's
st.html runs no scripts), redrawn from report.build's progress callback."""

import base64
import html
import math
import time

STAGES = [
    ("resolve", "Resolve the token"),
    ("market", "Read the marketplace record"),
    ("custody", "Rebuild the custody history"),
    ("checks", "Assess the risk categories"),
    ("widen", "Widen the search"),
    ("money", "Trace payments between wallets"),
    ("people", "Screen counterparties and names"),
    ("report", "Write the report"),
]
LABEL = {
    "Resolving asset": "resolve",
    "Reading marketplace records": "market",
    "Custody record": "custody",
    "Widening the search": "widen",
    "Reading every wallet's funding": "widen",
    "Following the money between wallets": "money",
    "Screening counterparties": "people",
    "Ready": "report",
}
TONE = {"find": "#0a84ff", "stat": "#8e8e93", "widen": "#bf5af2", "read": "#636366", "link": "#bf5af2",
        "trail": "#64d2ff", "name": "#ffd60a", "stage": "#8e8e93"}

CSS = """<style>
.nl{font-family:-apple-system,BlinkMacSystemFont,"SF Pro Text","Helvetica Neue",system-ui,sans-serif;color:#f5f5f7;background:#1c1c1e;border-radius:20px;padding:24px 26px;display:grid;grid-template-columns:minmax(260px,380px) 1fr;gap:22px;align-items:start;overflow:hidden}
@media(max-width:820px){.nl{grid-template-columns:1fr}}
.nl h4{margin:0 0 4px;font-size:21px;font-weight:700;letter-spacing:-.02em}
.nl .sub{color:#8e8e93;font-size:14px;line-height:1.45;margin-bottom:16px}
.nl .stats{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-bottom:12px}
.nl .stat{background:#2c2c2e;border-radius:12px;padding:10px 12px}
.nl .stat b{display:block;font-size:22px;font-weight:600;font-variant-numeric:tabular-nums;letter-spacing:-.02em}
.nl .stat span{font-size:12px;color:#8e8e93}
.nl .stages{list-style:none;margin:0 0 14px;padding:0;font-size:14px}
.nl .stages li{display:flex;align-items:center;gap:10px;padding:4px 0;color:#636366}
.nl .stages li i{width:16px;height:16px;border-radius:50%;border:1.5px solid #48484a;display:inline-flex;align-items:center;justify-content:center;font-style:normal;font-size:10px;flex:none}
.nl .stages li.done{color:#aeaeb2}.nl .stages li.done i{background:#30d158;border-color:#30d158;color:#000}
.nl .stages li.now{color:#f5f5f7;font-weight:600}.nl .stages li.now i{border-color:#0a84ff;box-shadow:0 0 0 0 #0a84ff;animation:nlpulse 1.4s infinite}
.nl .stages li.skip{color:#48484a;text-decoration:line-through}
.nl .stages li.wide.now i{border-color:#bf5af2;animation:nlpulsep 1.4s infinite}
.nl .why{background:rgba(191,90,242,.12);border-radius:12px;padding:10px 13px;font-size:13.5px;line-height:1.45;color:#e5d4f7;margin-bottom:14px}
.nl .why b{color:#bf5af2}
.nl .feed{font:12.5px/1.5 ui-monospace,"SF Mono",SFMono-Regular,Menlo,monospace;max-height:182px;overflow:hidden;-webkit-mask-image:linear-gradient(#000 70%,transparent)}
.nl .feed div{display:flex;gap:8px;padding:2px 0;color:#d1d1d6}
.nl .feed div:first-child{animation:nlin .45s ease-out}
.nl .feed i{width:7px;height:7px;border-radius:50%;margin-top:5px;flex:none}
.nl .bar{height:3px;background:#2c2c2e;border-radius:2px;overflow:hidden;margin-top:6px}
.nl .bar b{display:block;height:100%;background:#0a84ff;transition:width .3s}
.nl .sweep{transform-origin:50% 50%;animation:nlspin 3.2s linear infinite}
.nl .lit{animation:nlglow 1.6s ease-out}
@keyframes nlspin{to{transform:rotate(360deg)}}
@keyframes nlpulse{0%{box-shadow:0 0 0 0 rgba(10,132,255,.6)}100%{box-shadow:0 0 0 7px rgba(10,132,255,0)}}
@keyframes nlpulsep{0%{box-shadow:0 0 0 0 rgba(191,90,242,.6)}100%{box-shadow:0 0 0 7px rgba(191,90,242,0)}}
@keyframes nlin{from{opacity:0;transform:translateY(-6px)}to{opacity:1;transform:none}}
@keyframes nlglow{from{opacity:.2}to{opacity:1}}
</style>"""


RING_CSS = ("<style>.sweep{transform-origin:50% 50%;transform-box:view-box;animation:s 3.2s linear infinite}"
            ".lit{animation:g 1.6s ease-out}@keyframes s{to{transform:rotate(360deg)}}"
            "@keyframes g{from{opacity:.2}to{opacity:1}}</style>")

def letter(n):
    s = ""
    n += 1
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


class Panel:
    """Holds what the scan has reported so far and redraws the panel."""

    def __init__(self, slot, title="Building the report"):
        self.slot, self.title = slot, title
        self.t0 = time.monotonic()
        self.stage, self.done, self.widened, self.why = "resolve", set(), None, ""
        self.x = 0.0
        self.wallets, self.edges, self.read, self.links, self.bad = [], [], set(), [], set()
        self.feed = []
        self.n = dict(transfers=0, sales=0, read=0, holders=0, links=0, calls=0)
        self.last = 0.0
        self.draw(force=True)

    def __call__(self, label=None, x=None, ev=None):
        if label is not None:
            key = LABEL.get(label, "checks")
            order = [k for k, _ in STAGES]
            if order.index(key) > order.index(self.stage):
                self.done.update(order[: order.index(key)])
                self.stage = key
            if x is not None:
                self.x = max(self.x, x)
            self.draw(force=True)
            return
        if not ev:
            return
        k = ev.get("kind")
        self.n["calls"] = ev.get("calls", self.n["calls"])
        if k == "ring":
            self.wallets, self.edges = ev["wallets"][:80], [e for e in ev["edges"] if max(e) < 80]
            return self.draw(force=True)
        if k == "stat":
            self.n["transfers"], self.n["sales"] = ev.get("transfers", 0), ev.get("sales", 0)
        elif k == "widen":
            self.widened, self.why = True, ev["text"]
        elif k == "stage":
            self.n["holders"] = ev.get("holders", 0)
        elif k == "read":
            self.read.add(ev["addr"])
            self.n["read"], self.n["holders"] = ev.get("read", 0), ev.get("holders", self.n["holders"])
        elif k == "link":
            self.links.append((ev["a"], ev["b"], ev.get("strong")))
            self.n["links"] = ev.get("links", len(self.links))
        elif k == "trail" and ev.get("bad"):
            self.bad.add(ev.get("addr"))
        if k in ("find", "widen", "link", "trail", "name", "stat"):
            self.feed.insert(0, (k, self.name(ev["text"])))
            del self.feed[9:]
        self.draw(force=k in ("widen",))

    def name(self, text):
        """Wallet addresses in feed lines become the letters the report will use."""
        for i, a in enumerate(self.wallets[:200]):
            s = a[:6] + "…" + a[-4:]
            if s in text:
                text = text.replace(s, letter(i))
        return text

    def finish(self):
        self.done.update(k for k, _ in STAGES)
        self.stage = "report"
        self.draw(force=True)

    def ring(self):
        W = 360
        n = len(self.wallets)
        c, R = W / 2, W / 2 - 34
        pos = {}
        for i, a in enumerate(self.wallets):
            t = -math.pi / 2 + 2 * math.pi * i / max(n, 1)
            pos[a] = (c + R * math.cos(t), c + R * math.sin(t))
        s = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {W}" font-family="-apple-system,BlinkMacSystemFont,Helvetica,sans-serif">',
             '<defs><radialGradient id="nlg"><stop offset="0" stop-color="#0a84ff" stop-opacity=".35"/><stop offset="1" stop-color="#0a84ff" stop-opacity="0"/></radialGradient>'
             '<linearGradient id="nls" x1="0" x2="1"><stop offset="0" stop-color="#0a84ff" stop-opacity="0"/><stop offset="1" stop-color="#0a84ff" stop-opacity=".55"/></linearGradient></defs>',
             f'<circle cx="{c}" cy="{c}" r="{R + 18}" fill="url(#nlg)" opacity=".25"/>',
             f'<circle cx="{c}" cy="{c}" r="{R}" fill="none" stroke="#3a3a3c"/>',
             f'<circle cx="{c}" cy="{c}" r="{R * .55}" fill="none" stroke="#2c2c2e" stroke-dasharray="2 5"/>']
        # sweep, continuous across redraws: the delay matches the time elapsed
        el = time.monotonic() - self.t0
        sweep = "#bf5af2" if self.widened else "#0a84ff"
        s.append(f'<g class="sweep" style="animation-delay:-{el % 3.2:.2f}s"><path d="M{c} {c} L{c} {c - R - 14} A{R + 14} {R + 14} 0 0 1 {c + (R + 14) * math.sin(.7):.1f} {c - (R + 14) * math.cos(.7):.1f} Z" fill="{sweep}" opacity=".10"/>'
                 f'<line x1="{c}" y1="{c}" x2="{c}" y2="{c - R - 14}" stroke="{sweep}" stroke-opacity=".55" stroke-width="1.5"/></g>')
        seen = set()
        for i, j in self.edges:
            if i == j or (i, j) in seen:
                continue
            seen.add((i, j))
            (x1, y1), (x2, y2) = pos[self.wallets[i]], pos[self.wallets[j]]
            s.append(f'<path d="M{x1:.1f} {y1:.1f} Q{c} {c} {x2:.1f} {y2:.1f}" fill="none" stroke="#48484a" stroke-opacity=".55" stroke-width="1"/>')
        for a, b, strong in self.links:
            if a in pos and b in pos:
                (x1, y1), (x2, y2) = pos[a], pos[b]
                mx, my = (x1 + x2) / 2, (y1 + y2) / 2
                qx, qy = c + (mx - c) * .35, c + (my - c) * .35
                s.append(f'<path class="lit" d="M{x1:.1f} {y1:.1f} Q{qx:.1f} {qy:.1f} {x2:.1f} {y2:.1f}" fill="none" stroke="#bf5af2" stroke-width="{2.2 if strong else 1.4}" '
                         f'{"" if strong else "stroke-dasharray=" + chr(34) + "4 4" + chr(34)} stroke-opacity=".9"/>')
        r = 9 if n <= 24 else 6 if n <= 50 else 4
        for i, a in enumerate(self.wallets):
            x, y = pos[a]
            on = a in self.read
            col = "#ff453a" if a in self.bad else "#bf5af2" if on and self.widened else "#0a84ff"
            if on:
                s.append(f'<circle class="lit" cx="{x:.1f}" cy="{y:.1f}" r="{r + 5}" fill="{col}" opacity=".18"/>')
            s.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="{col if on or not self.widened else "#3a3a3c"}"/>')
            if r >= 9:
                s.append(f'<text x="{x:.1f}" y="{y + 3.5:.1f}" text-anchor="middle" font-size="9" font-weight="800" fill="#000">{letter(i)}</text>')
        if not n:
            s.append(f'<text x="{c}" y="{c + 4}" text-anchor="middle" font-size="12" fill="#636366">finding the wallets…</text>')
        s.append("</svg>")
        # st.html strips inline SVG, so the ring goes in as an image; its animations travel inside it
        svg = "".join(s).replace('<defs>', RING_CSS + '<defs>', 1)
        return (f'<img alt="Wallets being read" style="width:100%;max-width:380px;display:block;margin:auto" '
                f'src="data:image/svg+xml;base64,{base64.b64encode(svg.encode()).decode()}"/>')

    def draw(self, force=False):
        now = time.monotonic()
        if not force and now - self.last < .15:
            return
        self.last = now
        el = int(now - self.t0)
        order = [k for k, _ in STAGES]
        lis = []
        for k, label in STAGES:
            cls = "done" if k in self.done and k != self.stage else "now" if k == self.stage else ""
            if k in ("widen", "money", "people") and self.widened is None and self.stage == "report":
                cls = "skip"
            if k in ("widen", "money", "people"):
                cls += " wide"
            mark = "✓" if "done" in cls else ""
            extra = ""
            if k == "widen" and self.widened is None and order.index(self.stage) <= order.index("checks"):
                extra = ' <span style="color:#636366;font-weight:400">· only if something looks wrong</span>'
            if k == "widen" and self.n["holders"] and self.stage in ("widen", "money"):
                extra = f' <span style="color:#bf5af2;font-weight:400">· {self.n["read"]} of {self.n["holders"]} wallets read</span>'
            lis.append(f'<li class="{cls}"><i>{mark}</i>{html.escape(label)}{extra}</li>')
        stats = [("Transfers", self.n["transfers"]), ("Sales", self.n["sales"]), ("Wallets", len(self.wallets)),
                 ("Links found", self.n["links"]), ("Lookups", self.n["calls"]), ("Elapsed", f"{el // 60}:{el % 60:02d}")]
        feed = "".join(f'<div><i style="background:{TONE.get(k, "#8e8e93")}"></i><span>{html.escape(t)}</span></div>' for k, t in self.feed)
        why = (f'<div class="why"><b>Reading further.</b> The first pass found {html.escape(self.why)}. '
               "NFAX is now reading each wallet's full ETH history to see how they connect.</div>") if self.widened else ""
        sub = ("Most reports take about a minute. If something looks wrong, "
               "NFAX reads further, which can take several minutes.")
        body = (f'{CSS}<div class="nl"><div>{self.ring()}<div class="bar"><b style="width:{min(100, self.x * 100):.0f}%"></b></div></div>'
                f'<div><h4>{html.escape(self.title)}</h4><div class="sub">{sub}</div>'
                f'<div class="stats">{"".join(f"<div class=stat><b>{v:,}</b><span>{k}</span></div>" if isinstance(v, int) else f"<div class=stat><b>{v}</b><span>{k}</span></div>" for k, v in stats)}</div>'
                f'{why}<ul class="stages">{"".join(lis)}</ul><div class="feed">{feed}</div></div></div>')
        try:
            self.slot.html(body)
        except Exception:
            pass
