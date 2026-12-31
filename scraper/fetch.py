"""公式サイトへのアクセス。

GitHub Actions（米国）から公式サイトまでは1リクエスト約10秒かかる（2026/9/26 実測）。
そのため同時に数本（WORKERS）まで並行して取り、1回の実行は時間の上限（BUDGET 秒）で打ち切る。
取り切れなかった分は5分後の次の実行で続きから取る。リクエストの開始は INTERVAL 秒ずつずらす。
"""
from __future__ import annotations

import os
import re
import threading
import time
from collections import Counter

import requests

BASE = "https://www.boatrace.jp/owpc/pc/race"
SITE_URL = os.environ.get("SITE_URL", "https://example.com")
UA = f"Mozilla/5.0 (compatible; BoatYosouBot/1.0; +{SITE_URL}/about)"
INTERVAL = float(os.environ.get("FETCH_INTERVAL", "0.5"))
BUDGET = float(os.environ.get("FETCH_BUDGET", "270"))   # 8分の制限に公開(最大2分半)まで収める
WORKERS = int(os.environ.get("FETCH_WORKERS", "6"))


def error_kind(e: Exception) -> str:
    """失敗の種類（短い名前）。HTTP の失敗は状態コード、つながらないときは原因の種類"""
    resp = getattr(e, "response", None)
    if isinstance(e, requests.HTTPError) and resp is not None:
        return f"HTTP {resp.status_code}"
    text = str(e)
    if isinstance(e, requests.exceptions.ConnectTimeout):
        return "ConnectTimeout"
    if isinstance(e, requests.exceptions.ReadTimeout):
        return "ReadTimeout"
    if isinstance(e, requests.exceptions.SSLError):
        return "SSLError"
    if isinstance(e, requests.exceptions.ConnectionError):
        if re.search(r"NameResolution|Name or service not known|Temporary failure in name resolution|getaddrinfo", text):
            return "DNS"
        if "refused" in text.lower():
            return "ConnectionRefused"
        if "reset" in text.lower() or "aborted" in text.lower() or "RemoteDisconnected" in text:
            return "ConnectionReset"
        return "ConnectionError"
    return type(e).__name__


class Fetcher:
    def __init__(self, max_requests: int = 400, budget: float | None = None):
        self.s = requests.Session()
        adapter = requests.adapters.HTTPAdapter(pool_connections=WORKERS, pool_maxsize=WORKERS)
        self.s.mount("https://", adapter)
        self.s.headers.update({"User-Agent": UA, "Accept-Language": "ja"})
        self.count = 0
        self.errors = 0          # 2回やっても取れなかった読みの数（遅れの見張り tools/delay_monitor.py が見る）
        self.max_requests = max_requests
        self.started = time.time()
        self.budget = BUDGET if budget is None else budget
        self._last = 0.0
        self._lock = threading.Lock()
        # 失敗の中身（2026-12-31 16:54 の回は読みが全部失敗したのに、どう断られたかがログ（管理者しか読めない）にしか無かった）
        self.err_kinds: Counter = Counter()   # 失敗した試しの種類ごとの数（HTTP 403・DNS・ConnectTimeout など）
        self.err_samples: list = []           # 最初の数件の中身（種類・ページ・秒・応答のヘッダーと本文の頭）

    @property
    def exhausted(self) -> bool:
        return self.count >= self.max_requests or time.time() - self.started > self.budget

    def _slot(self):
        """リクエストの開始を INTERVAL 秒ずつずらす（並行でも一斉には送らない）"""
        with self._lock:
            if self.exhausted:
                raise RuntimeError("request budget exhausted")
            wait = self._last + INTERVAL - time.time()
            if wait > 0:
                time.sleep(wait)
            self._last = time.time()
            self.count += 1

    def get(self, page: str, **params) -> str:
        for attempt in range(2):
            self._slot()
            t = time.time()
            try:
                r = self.s.get(f"{BASE}/{page}", params=params, timeout=(10, 40))
                r.raise_for_status()
                r.encoding = "utf-8"
                return r.text
            except requests.RequestException as e:
                self.note_error(e, page, attempt, time.time() - t)
                if attempt == 1:
                    self.errors += 1
                    raise
                time.sleep(2)
        raise RuntimeError("unreachable")

    SAMPLES = 5
    HEADERS = ("server", "content-type", "content-length", "retry-after", "via", "x-cache", "x-akamai-request-id",
               "x-amz-cf-id", "x-amz-cf-pop", "cf-ray", "location", "date")

    def note_error(self, e: Exception, page: str, attempt: int, sec: float) -> None:
        """失敗した試しを1つ数える。中身は最初の SAMPLES 件だけ残す（公式の公開ページの応答なので、鍵や個人の情報は入らない）"""
        kind = error_kind(e)
        with self._lock:
            self.err_kinds[kind] += 1
            if len(self.err_samples) >= self.SAMPLES:
                return
            row = {"kind": kind, "page": page, "try": attempt + 1, "sec": round(sec, 2), "at": time.strftime("%H:%M:%S"),
                   "msg": re.sub(r"\s+", " ", str(e))[:240]}
            resp = getattr(e, "response", None)
            if resp is not None:
                row["status"] = resp.status_code
                row["headers"] = {k: resp.headers[k][:120] for k in self.HEADERS if k in resp.headers}
                try:
                    body = re.sub(r"<[^>]+>", " ", resp.text or "")
                    row["body"] = re.sub(r"\s+", " ", body).strip()[:200]
                except Exception:
                    pass
            self.err_samples.append(row)

    def index(self, hd):
        return self.get("index", hd=hd)

    def racelist(self, jcd, rno, hd):
        return self.get("racelist", rno=rno, jcd=jcd, hd=hd)

    def beforeinfo(self, jcd, rno, hd):
        return self.get("beforeinfo", rno=rno, jcd=jcd, hd=hd)

    def result(self, jcd, rno, hd):
        return self.get("raceresult", rno=rno, jcd=jcd, hd=hd)

    def odds3t(self, jcd, rno, hd):
        return self.get("odds3t", rno=rno, jcd=jcd, hd=hd)

    def oddstf(self, jcd, rno, hd):
        return self.get("oddstf", rno=rno, jcd=jcd, hd=hd)

    def odds2tf(self, jcd, rno, hd):
        return self.get("odds2tf", rno=rno, jcd=jcd, hd=hd)

    def oriten(self, jcd, rno, hd):
        """オリジナル展示データ（一周・まわり足・直線など。各場が計測し BOATCAST が公開）。未公開なら None"""
        self._slot()
        try:
            r = self.s.get(f"https://race.boatcast.jp/txt/{jcd}/bc_oriten_{hd}_{jcd}_{int(rno):02d}.txt", timeout=20)
        except requests.RequestException:
            return None
        if r.status_code != 200:
            return None
        r.encoding = "utf-8"
        return r.text
