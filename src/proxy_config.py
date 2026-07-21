"""Central proxy configuration.

If your network blocks outbound requests to Reddit/DuckDuckGo (see
README "Troubleshooting network issues"), set a proxy here OR via the
HTTPS_PROXY/HTTP_PROXY environment variables (requests reads those
automatically -- no code change needed for that route).

To hardcode a proxy instead of using env vars, just fill in PROXY_URL
below, e.g.:
    PROXY_URL = "http://your-proxy-host:port"
    PROXY_URL = "http://username:password@your-proxy-host:port"
"""
import os

PROXY_URL = None  # <-- set this string to hardcode a proxy, or leave None to use env vars / no proxy


def get_proxies():
    """Returns a requests-compatible proxies dict, or None."""
    proxy = PROXY_URL or os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY")
    if proxy:
        return {"http": proxy, "https": proxy}
    return None
