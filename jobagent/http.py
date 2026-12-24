"""Polite HTTP: a clear user agent, timeouts, and retries for temporary errors only."""
import time

import requests

HEADERS = {"User-Agent": "personal-job-search/1.0"}
RETRY = {429, 500, 502, 503, 504}


def get(url, tries=3, timeout=25, **kw):
    for n in range(tries):
        try:
            r = requests.get(url, headers=HEADERS, timeout=timeout, **kw)
            if r.status_code not in RETRY:
                r.raise_for_status()
                return r
            error = requests.HTTPError(f"{r.status_code} for {url}", response=r)
        except (requests.ConnectionError, requests.Timeout) as e:
            error = e
        if n < tries - 1:
            time.sleep(2 ** n)
    raise error
