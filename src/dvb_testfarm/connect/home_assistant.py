# SPDX-License-Identifier: GPL-2.0-or-later
"""Ask Home Assistant something, through its own interface for programs."""

import json
import re
import urllib.error
import urllib.request

from ..outcome import NoResult, Reason
from ..secrets import HIDDEN


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """The token must not travel to another address."""

    def redirect_request(self, *arguments):
        return None


class HomeAssistantServer:
    """url: such as https://home-assistant.example.com:8123; token: a Secret."""

    def __init__(self, url, token):
        if not re.fullmatch(r"https?://[^/?#@\s]+/?", url):
            raise ValueError("the address must be like https://example.com:8123, without a login")
        self._url, self._token = url.rstrip("/"), token
        # No proxy either, whatever the environment says: it would get the token.
        self._opener = urllib.request.build_opener(NoRedirect, urllib.request.ProxyHandler({}))

    def __repr__(self):
        return "<HomeAssistantServer>"

    def ask(self, path, data=None):
        """Return the answer. With `data` it is a request to do something."""
        value = self._token.reveal()
        HIDDEN.add(value)
        request = urllib.request.Request(
            f"{self._url}/api/{path}",
            data=None if data is None else json.dumps(data).encode(),
            headers={"Authorization": f"Bearer {value}", "Content-Type": "application/json"},
        )
        try:
            with self._opener.open(request, timeout=10) as answer:
                return json.load(answer)
        except urllib.error.HTTPError as error:
            why = {401: "it refuses the token", 404: "it does not know that name"}
            text = why.get(error.code, f"it answers {error.code}")
        except (OSError, ValueError) as error:  # its text can hold the address
            text = f"no answer ({type(error).__name__})"
        raise NoResult(Reason.CONNECTION, f"Home Assistant: {text}") from None
