"""Retrieve public metadata and media without browser execution or private network access."""

import base64
import hashlib
import ipaddress
import json
import re
import socket
from urllib.parse import unquote_to_bytes, urljoin, urlsplit

import certifi
import urllib3

from .. import chain
from ..data import DataError

PIN = "https://gateway.pinata.cloud/ipfs/"
FIELDS = ("animation_url", "image", "image_url", "imageUrl", "image_data")
CID = re.compile(r"(?:Qm[1-9A-HJ-NP-Za-km-z]{44}|[bB][a-zA-Z2-7]{30,}|k[a-z0-9]{30,})")


def classify(uri):
    if not isinstance(uri, str):
        return "Unknown", ""
    u = uri.strip()
    s = urlsplit(u)
    host = s.hostname or ""
    if s.scheme == "data":
        return "Embedded", u
    if s.scheme == "ipfs":
        part = u[7:].removeprefix("ipfs/")
        if CID.fullmatch(part.split("/")[0]):
            return "IPFS", PIN + part
        return "Unknown", ""
    if s.scheme == "ar":
        return classify("https://arweave.net/" + u[5:])
    if s.scheme not in ("http", "https") or not host:
        return "Unknown", ""
    if (
        host in ("ipfs.io", "gateway.pinata.cloud", "cloudflare-ipfs.com", "dweb.link")
        and s.path.startswith("/ipfs/")
        and CID.fullmatch(s.path.split("/")[2])
    ):
        return "IPFS", u
    if ".ipfs." in host and CID.fullmatch(host.split(".")[0]):
        return "IPFS", u
    if host == "arweave.net" and re.fullmatch(
        "[A-Za-z0-9_-]{43}", s.path.split("/")[1] if s.path else ""
    ):
        return "Arweave", u
    return "Web", u


def download(run, url, cap, redirects=3):
    p = urlsplit(url)
    if (
        p.scheme != "https"
        or p.port not in (None, 443)
        or p.username is not None
        or not p.hostname
    ):
        raise DataError("Only public HTTPS resources are fetched")
    ips = {
        t[4][0] for t in socket.getaddrinfo(p.hostname, 443, type=socket.SOCK_STREAM)
    }
    if not ips or any(
        not ipaddress.ip_address(ip).is_global or ipaddress.ip_address(ip).is_multicast
        for ip in ips
    ):
        raise DataError("Non-public media destination")
    pool = urllib3.HTTPSConnectionPool(
        sorted(ips)[0],
        port=443,
        server_hostname=p.hostname,
        assert_hostname=p.hostname,
        cert_reqs="CERT_REQUIRED",
        ca_certs=certifi.where(),
    )
    try:
        resp = pool.urlopen(
            "GET",
            p.path + ("?" + p.query if p.query else ""),
            headers={"Host": p.hostname, "Accept-Encoding": "identity"},
            preload_content=False,
            redirect=False,
            retries=False,
            timeout=run.reserve(),
        )
        if 300 <= resp.status < 400 and redirects and resp.headers.get("Location"):
            return download(
                run, urljoin(url, resp.headers["Location"]), cap, redirects - 1
            )
        if resp.status != 200:
            raise DataError(f"HTTP {resp.status}")
        if resp.headers.get("Content-Encoding", "identity") != "identity":
            raise DataError("Encoded resource requires manual review")
        b = resp.read(cap + 1, decode_content=False)
        if len(b) > cap:
            raise DataError("Resource exceeds inspection limit")
        return b, resp.headers.get("Content-Type", "").split(";")[0]
    finally:
        pool.close()


def resource(run, url, metadata):
    cap = 2_000_000 if metadata else 8_000_000

    def fetch():
        if url.lower().startswith("data:"):
            head, payload = url.split(",", 1)
            b = unquote_to_bytes(payload)
            if ";base64" in head.lower():
                b = base64.b64decode(b, validate=True)
            mime = head[5:].split(";")[0]
        else:
            try:
                b, mime = download(run, url, cap)
            except DataError as e:
                if not str(e).startswith(
                    ("HTTP 429", "HTTP 5", "HTTP 404", "HTTP 410")
                ):
                    raise
                b, mime = download(run, url, cap)
        if not b or len(b) > cap:
            raise DataError("Empty or oversized response")
        if metadata:
            obj = json.loads(b)
            if not isinstance(obj, dict):
                raise DataError("Metadata is not an object")
            return dict(status=200, json=obj)
        if mime == "text/html" or b.lstrip().lower().startswith(
            (b"<!doctype html", b"<html")
        ):
            raise DataError("HTML response, verify artwork separately")
        return dict(
            size=len(b),
            digest=hashlib.sha256(b).hexdigest(),
            mime=mime,
            external=bool(
                re.search(rb'(?:href|src|url)\s*[=(]\s*["\x27]?https?://', b, re.I)
            ),
        )

    if url.lower().startswith("data:"):
        return fetch()
    return run.read("http" if metadata else "media", {"url": url}, fetch, True)


def get(run, url, metadata):
    try:
        rec = resource(run, url, metadata)
    except Exception:
        if not url.startswith(PIN):
            raise
        rec = resource(run, "https://ipfs.io/ipfs/" + url[len(PIN) :], metadata)
    if metadata:
        if rec.get("status") != 200 or not isinstance(rec.get("json"), dict):
            raise DataError("Metadata unavailable or unreadable")
        return rec["json"]
    return rec


def fetch(scan, c, label, url, metadata, kind):
    """Read a resource. A 404/410 from an ordinary web host (after one retry)
    means the file is gone: red. Any other failure means unreachable: gray."""
    try:
        got = get(scan, url, metadata)
        c.test("Loads", "yes" + ("" if metadata else f" · {got['mime']} · {got['size']:,} bytes"), "pass", group=label)
        return got
    except Exception as e:
        reason = str(e) if isinstance(e, DataError) else type(e).__name__
        gone = kind == "Web" and reason in ("HTTP 404", "HTTP 410")
        c.test("Loads", f"no · {reason}" + (" (file deleted)" if gone else ""), "flag" if gone else "na", group=label)
        if gone:
            c.add(
                f"The {label} is gone: {urlsplit(url).hostname} answered {reason} (not found) twice.",
                "Priority",
                [url[:500]],
            )
        else:
            c.gap(f"{label} · {reason}")
            c.failures.append(label)
        return None


ITEM = {"image": "image", "animation_url": "animation", "image_data": "image"}


def run(scan, r, c, nft):
    c.scope = "Observed resource paths and bounded retrieval. Availability can change. Content identifiers are classified by syntax. No independent pinning or DAG verification."
    edition = r.standard == "ERC1155"
    uri = scan.attempt(
        c,
        "Contract metadata",
        lambda: chain.call(
            scan,
            r.contract,
            "uri(uint256)" if edition else "tokenURI(uint256)",
            chain.u256(r.token_id),
        ),
    )
    if not uri:
        uri = (nft or {}).get("metadata_url")
        if not uri:
            c.gap("No usable metadata reference.")
            return
        c.add("The contract returned no metadata link, so OpenSea's copy was used.", "Review")
    uri = uri.replace("{id}", chain.u256(r.token_id))
    kind, url = classify(uri)
    STORE = {"Web": "ordinary website", "IPFS": "IPFS (content-addressed)", "Arweave": "Arweave (permanent)", "Embedded": "on-chain (inside the contract)"}
    c.test("Stored on", STORE.get(kind, kind) + (f" · {urlsplit(url).hostname}" if kind == "Web" else ""), "info" if kind == "Web" else "pass", [] if kind == "Embedded" or not url else [uri[:500]], group="metadata")
    if not url:
        c.gap("Unrecognized metadata format.")
        return
    c.add(
        f"The metadata is on an ordinary website, {urlsplit(url).hostname}, so the project can change or remove it."
        if kind == "Web"
        else f"Metadata location: {kind}.",
        "Context",
        [] if kind == "Embedded" else [uri[:500]],
    )
    meta = fetch(scan, c, "metadata", url, True, kind)
    if not meta:
        c.gap("No readable metadata fields.")
        return
    seen = set()
    for k in FIELDS:
        value = meta.get(k)
        if not value:
            continue
        if not isinstance(value, str):
            c.gap(k + " · unexpected field type")
            continue
        if k == "image_data" and value.lstrip().startswith("<svg"):
            value = (
                "data:image/svg+xml;base64," + base64.b64encode(value.encode()).decode()
            )
        if value in seen:
            continue
        seen.add(value)
        typ, media = classify(value)
        if not media:
            c.gap(k + " · unresolved location")
            continue
        c.test("Stored on", STORE.get(typ, typ) + (f" · {urlsplit(media).hostname}" if typ == "Web" else ""), "flag" if typ == "Web" else "pass", [] if typ == "Embedded" else [value[:500]], group=k)
        c.add(
            f"The {ITEM.get(k, k)} is on an ordinary website, {urlsplit(media).hostname}, so it can be changed or taken down."
            if typ == "Web"
            else f"{k} location: {typ}.",
            "Review" if typ == "Web" else "Context",
            [] if typ == "Embedded" else [value[:500]],
        )
        result = fetch(scan, c, k, media, False, typ)
        if result:
            c.add(
                f"{k} · {result['size']:,} bytes · {result['mime']} · SHA-256 {result['digest']}"
            )
            if result["external"]:
                c.test("Depends on other websites", "yes", "flag", group=k)
                c.add("The artwork file loads code or images from other websites; it can break if they go offline.", "Review")
    if not seen:
        c.gap("No recognized media fields in metadata.")
