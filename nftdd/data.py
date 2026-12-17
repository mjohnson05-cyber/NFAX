"""Request-scoped evidence ledger with immutable replay archives and resumable reads."""

import fcntl
import hashlib
import json
import os
import tempfile
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

from .models import utc

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "cache"


def env(key):
    if key in os.environ:
        return os.environ[key]
    p = ROOT / ".env"
    if p.exists():
        for line in p.read_text().splitlines():
            k, _, v = line.partition("=")
            if k.strip() == key:
                return v.strip().strip("\"'")
    return ""


# Records fetched by fill-mode runs, for refreshing replay archives.
FILLED = {}


class DataError(Exception):
    pass


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def atomic(path, record):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        try:
            json.dump(record, f)
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


class Run:
    def __init__(
        self,
        offline=False,
        archive=None,
        deep=False,
        cache=None,
        cancel=None,
        seconds=None,
        limit=None,
        fill=False,
    ):
        # fill: replay from the archive, fetch only what it lacks, and keep the new
        # records in self.filled so a maintainer can write a refreshed archive.
        self.fill = fill
        self.filled = {}
        self.offline = offline or (bool(archive) and not fill)
        self.cache = Path(cache or CACHE_DIR)
        self.archive = zipfile.ZipFile(archive) if archive else None
        self.deep = deep
        self.cancel = cancel or threading.Event()
        self.deadline = time.monotonic() + (
            seconds if seconds is not None else 600 if deep else 90
        )
        self.limit = limit if limit is not None else 1200 if deep else 150
        self.calls = 0
        self.sources = {}
        self.lock = threading.Lock()
        self.locks = {}
        self.head = None
        self.head_hash = ""
        self.memo = {}

    def close(self):
        if self.archive:
            self.archive.close()

    def remaining(self):
        if self.cancel.is_set():
            raise DataError("Scan canceled")
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise DataError("Time limit reached")
        return left

    def reserve(self, throttle=False):
        self.remaining()
        if self.offline:
            raise DataError("Offline • no stored response")
        with self.lock:
            if self.calls >= self.limit:
                raise DataError("Request budget exhausted")
            self.calls += 1
        if throttle:
            self.cache.mkdir(exist_ok=True, parents=True)
            with (self.cache / "provider.lock").open("a+") as f:
                fcntl.flock(f, fcntl.LOCK_EX)
                f.seek(0)
                try:
                    last = float(f.read())
                except ValueError:
                    last = 0
                time.sleep(
                    min(self.remaining(), max(0, min(0.37, last + 0.37 - time.time())))
                )
                f.seek(0)
                f.truncate()
                f.write(str(time.time()))
                f.flush()
        return min(12, self.remaining())

    def read(self, ns, key, fetch, mutable=False):
        code = digest(key)[:32]
        label = key.get("action") or key.get("path") or ns
        path = self.cache / "v2" / ns / (code + ".json")
        ref = ns + "/" + code + ".json"
        with self.lock:
            lock = self.locks.setdefault(ref, threading.Lock())
        with lock:
            if ref in self.memo:
                result = self.memo[ref]
                if isinstance(result, DataError):
                    raise result
                return result
            meta = dict(
                source=ns,
                lookup=label,
                id=code,
                scope={
                    k: v
                    for k, v in key.items()
                    if k
                    in (
                        "address",
                        "txhash",
                        "fromBlock",
                        "toBlock",
                        "startblock",
                        "endblock",
                        "page",
                        "offset",
                        "tag",
                        "to",
                        "contractaddresses",
                    )
                },
            )
            if key.get("data"):
                meta["scope"]["selector"] = key["data"][:10]
            try:
                try:
                    if self.archive:
                        rec = json.loads(self.archive.read(ref))
                    else:
                        p = (
                            path
                            if path.exists() or (mutable and not self.offline)
                            else self.cache / ref
                        )
                        rec = json.loads(p.read_text())
                    stamp = float(rec["t"])
                    value = rec["data"]
                    if "digest" in rec and digest(value) != rec["digest"]:
                        raise ValueError()
                    fresh = not mutable or 0 <= time.time() - stamp < 900
                    found = self.offline or fresh or bool(self.archive)
                except (KeyError, OSError, ValueError, TypeError, zipfile.BadZipFile):
                    found = False
                if self.archive and self.fill and not found:
                    rec = None
                    for q in (path, self.cache / ref):
                        try:
                            rec = json.loads(q.read_text())
                            break
                        except (OSError, ValueError):
                            continue
                    if rec and "data" in rec:
                        value, stamp, found = rec["data"], float(rec["t"]), True
                        self.filled[ref] = FILLED[ref] = rec
                if not found:
                    if self.offline:
                        raise DataError("Offline • missing or invalid record")
                    value = fetch()
                    stamp = time.time()
                    # "0x" is an empty eth_call (not cached) but a real eth_getCode
                    # answer: the address is an ordinary wallet.
                    if value is not None and (value != "0x" or key.get("action") == "eth_getCode"):
                        rec = dict(t=stamp, data=value, digest=digest(value))
                        atomic(path, rec)
                        if self.fill:
                            self.filled[ref] = FILLED[ref] = rec
                meta.update(
                    observed=utc(stamp),
                    timestamp=stamp,
                    status="Replay"
                    if self.offline
                    else "Cache"
                    if found
                    else "Fetched",
                    digest=digest(value),
                )
                self.memo[ref] = value
                return value
            except Exception as e:
                error = e if isinstance(e, DataError) else DataError(type(e).__name__)
                self.memo[ref] = error
                meta.update(status="Unavailable", reason=str(error))
                raise error from None
            finally:
                with self.lock:
                    self.sources[ref] = meta

    def request(self, url, params, headers, es):
        for i in range(3):
            try:
                r = requests.get(
                    url,
                    params=params,
                    headers=headers,
                    timeout=self.reserve(es),
                    allow_redirects=False,
                )
                if r.status_code in (401, 403):
                    raise DataError("Provider rejected credentials")
                if not es and r.status_code == 404:
                    return None
                if r.status_code == 429 or r.status_code >= 500:
                    delay = max(i + 1, int(r.headers.get("Retry-After", "0") or 0))
                    if delay > 10:
                        raise DataError("Provider throttled this request")
                    time.sleep(min(self.remaining(), delay))
                    continue
                if r.status_code != 200:
                    raise DataError(f"HTTP {r.status_code}")
                j = r.json()
                if not isinstance(j, dict):
                    raise DataError("Invalid provider response")
                if not es:
                    return j
                v = j.get("result")
                if (
                    "rate limit"
                    in str(j.get("error") or (v if isinstance(v, str) else ""))[
                        :300
                    ].lower()
                ):
                    time.sleep(min(self.remaining(), 1 + i))
                    continue
                if j.get("error"):
                    raise DataError(
                        "Call reverted"
                        if "revert" in str(j["error"]).lower()
                        else "RPC error"
                    )
                if "jsonrpc" in j or j.get("status") == "1":
                    if v is None:
                        raise DataError("Missing provider result")
                    return v
                if v == [] and "no " in str(j.get("message")).lower():
                    return []
                if any(x in str(v).lower() for x in ("window", "timeout", "smaller")):
                    raise DataError("Range too large")
                raise DataError("Provider could not answer this query")
            except (requests.RequestException, ValueError):
                if i == 2:
                    raise DataError("Provider timeout or invalid JSON") from None
        raise DataError("Rate limit or provider outage")

    def es(self, mutable=False, **params):
        def fetch():
            key = env("ETHERSCAN_API_KEY")
            if not key:
                raise DataError("Missing Etherscan key")
            val = self.request(
                "https://api.etherscan.io/v2/api",
                dict(params, chainid=1, apikey=key),
                {},
                True,
            )
            shape = {"proxy": str}.get(params["module"], list)
            if params["action"] in (
                "eth_getTransactionReceipt",
                "eth_getTransactionByHash",
                "eth_getBlockByNumber",
            ):
                shape = dict
            if not isinstance(val, shape):
                raise DataError("Invalid data shape")
            if params["action"] == "eth_getTransactionReceipt" and not isinstance(
                val.get("logs"), list
            ):
                raise DataError("Missing receipt logs")
            return val

        return self.read("etherscan", params, fetch, mutable)

    def os(self, path, **params):
        def fetch():
            key = env("OPENSEA_API_KEY")
            if not key:
                raise DataError("Missing OpenSea key")
            return self.request(
                "https://api.opensea.io/api/v2" + path,
                params,
                {"x-api-key": key},
                False,
            )

        return self.read("opensea", dict(path=path, **params), fetch, True)

    def attempt(self, check, label, fn, default=None, essential=False):
        try:
            return fn()
        except Exception as e:
            check.gap(
                f"{label} · {str(e) if isinstance(e, DataError) else type(e).__name__}"
            )
            if essential or label == check.title:
                check.failures.append(label)
            return default

    def parallel(self, check, fn, items, label, essential=False):
        def work(item):
            return self.attempt(check, label, lambda: fn(item), essential=essential)

        with ThreadPoolExecutor(max_workers=4) as pool:
            return list(pool.map(work, items))
