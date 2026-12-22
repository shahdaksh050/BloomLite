"""Restrict yfinance HTTP calls, including consent URLs, to public Yahoo hosts."""

from urllib.parse import urljoin, urlparse

from curl_cffi.requests import Session

from app.core.security import SSRFError, validate_external_url


class YahooSession(Session):
    def request(self, method, url, **kwargs):
        follow = kwargs.pop("allow_redirects", True)
        for _ in range(5):
            parsed = urlparse(url)
            if parsed.scheme != "https" or not (parsed.hostname or "").endswith(".yahoo.com"):
                raise SSRFError("Unexpected Yahoo endpoint")
            validate_external_url(url)
            response = super().request(method, url, allow_redirects=False, **kwargs)
            if not follow or response.status_code not in (301, 302, 303, 307, 308):
                return response
            location = response.headers.get("location")
            if not location:
                raise SSRFError("Missing Yahoo redirect location")
            url = urljoin(url, location)
            kwargs.pop("params", None)
            if response.status_code in (301, 302, 303):
                method = "GET"
                kwargs.pop("data", None)
                kwargs.pop("json", None)
        raise SSRFError("Too many Yahoo redirects")


yahoo_session = YahooSession(impersonate="chrome", timeout=10, trust_env=False)
