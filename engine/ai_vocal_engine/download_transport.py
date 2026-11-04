"""Bounded HTTPS transport. No cookies, automatic redirects, proxy or credentials."""
from contextlib import contextmanager
import http.client
import ssl
from urllib.parse import urlsplit, urljoin

from .model_registry import InferenceError


class HttpsTransport:
    def __init__(self, context=None, port=443):
        # Test embedding may trust its own local CA; the production worker never
        # accepts a CA/port/TLS override from protocol or environment variables.
        self.context = context or ssl.create_default_context()
        if self.context.verify_mode != ssl.CERT_REQUIRED or not self.context.check_hostname:
            raise ValueError("TLS certificate and hostname verification are mandatory")
        self.context.minimum_version = ssl.TLSVersion.TLSv1_2
        self.port = port

    @contextmanager
    def open(self, source, headers, policy, cancelled):
        url = source
        connection = None
        try:
            for hop in range(policy["max_redirects"] + 1):
                if cancelled.is_set():
                    raise InferenceError("CANCELLED", "Transfer canceled.")
                parts = urlsplit(url)
                if (parts.scheme != "https" or parts.username or parts.password or parts.fragment or
                        not parts.hostname or parts.port not in (None, self.port) or
                        parts.hostname.lower() not in policy["redirect_hosts"] or len(url) > 8192):
                    raise InferenceError("DOWNLOAD_REDIRECT", "HTTPS destination is not approved by the exact asset's redirect policy.")
                connection = http.client.HTTPSConnection(parts.hostname, self.port, timeout=5, context=self.context)
                connection.connect()
                connection.sock.settimeout(2)
                path = parts.path or "/"
                if parts.query:
                    path += "?" + parts.query
                connection.request("GET", path, headers={"Accept-Encoding": "identity", "User-Agent": "AI-Vocal-Studio/0.2.2", **headers})
                response = connection.getresponse()
                if response.status in (301, 302, 303, 307, 308):
                    locations = response.headers.get_all("Location", [])
                    if len(locations) != 1 or hop == policy["max_redirects"]:
                        raise InferenceError("DOWNLOAD_REDIRECT", "Redirect limit or malformed Location header.")
                    url = urljoin(url, locations[0])
                    connection.close()
                    continue
                yield response
                return
            raise InferenceError("DOWNLOAD_REDIRECT", "Redirect limit exceeded.")
        finally:
            if connection:
                connection.close()
