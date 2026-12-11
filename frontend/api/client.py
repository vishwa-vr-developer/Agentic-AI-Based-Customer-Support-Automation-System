"""The only module that talks to the network.

It adds the access token, applies timeouts, unwraps the API envelope and turns every
failure into an :class:`ApiError` whose message is safe to show.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

transport: httpx.BaseTransport | None = None  # tests replace the network here
# Loading the certificate store takes tens of milliseconds, and a page makes several calls.
# Only this is shared: each call still gets its own client, so no state crosses users.
_ssl_context = httpx.create_ssl_context()


@dataclass(frozen=True)
class Reply:
    data: Any
    message: str
    status: int


class ApiError(Exception):
    """``status`` is 0 when no response arrived."""

    def __init__(self, status: int, code: str, message: str, *, details: Any = None) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, code, message, details

    @property
    def outcome_unknown(self) -> bool:
        """The server may or may not have carried out the request."""
        return self.status == 0 or self.status >= 500


class ApiClient:
    def __init__(
        self,
        base_url: str,
        *,
        token: str | None = None,
        timeout: float = 20.0,
        on_unauthorized: Callable[[], None] | None = None,
        on_write: Callable[[], None] | None = None,
    ) -> None:
        self.base_url = base_url
        self.timeout = timeout
        self._token = token
        self._on_unauthorized = on_unauthorized
        self._on_write = on_write

    def __repr__(self) -> str:  # never the token
        return f"<ApiClient {self.base_url} signed_in={self._token is not None}>"

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
        form: dict[str, str] | None = None,
        files: dict[str, tuple[str, bytes, str]] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
        expire_on_401: bool = True,
    ) -> Reply:
        headers = dict(headers or {})
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        params = {k: v for k, v in (params or {}).items() if v is not None}
        try:
            with httpx.Client(
                base_url=self.base_url, timeout=timeout or self.timeout, transport=transport,
                verify=_ssl_context,
            ) as http:
                response = http.request(
                    method, path, params=params or None, json=json, data=form, files=files, headers=headers
                )
        except httpx.TimeoutException:
            raise ApiError(0, "TIMEOUT", "The support service took too long to answer.") from None
        except httpx.HTTPError:
            raise ApiError(
                0, "UNAVAILABLE", "The support service cannot be reached. Please try again shortly."
            ) from None
        finally:
            if method != "GET" and self._on_write:
                self._on_write()  # even a failed write may have changed something

        try:
            body = response.json()
        except ValueError:
            raise ApiError(
                response.status_code, "BAD_RESPONSE", "The support service sent an unexpected answer."
            ) from None

        if response.is_success:
            if isinstance(body, dict) and "success" in body and "data" in body:
                return Reply(body["data"], str(body.get("message") or ""), response.status_code)
            return Reply(body, "", response.status_code)

        if response.status_code == 401 and expire_on_401 and self._token and self._on_unauthorized:
            self._on_unauthorized()
        raise _error(response, body)


def _error(response: httpx.Response, body: Any) -> ApiError:
    body = body if isinstance(body, dict) else {}
    error = body.get("error") or {}
    code = str(error.get("code") or "HTTP_ERROR")
    details = error.get("details")
    message = str(body.get("message") or "The request failed.")
    if code == "VALIDATION_ERROR" and isinstance(details, list):
        fields = "; ".join(
            f"{str(d.get('field', '')).split('.')[-1]}: {d.get('message', '')}" for d in details
        )
        message = f"{message} ({fields})"
    elif response.status_code == 429 and response.headers.get("Retry-After"):
        message = f"{message}. Try again in {response.headers['Retry-After']} seconds."
    elif response.status_code == 500 and response.headers.get("X-Request-ID"):
        message = f"{message}. Reference: {response.headers['X-Request-ID']}"
    return ApiError(response.status_code, code, message, details=details)
