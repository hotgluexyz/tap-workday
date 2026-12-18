"""Workday OAuth 2.0 token refresh for the Hotglue --access-token CLI flow."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from urllib.parse import quote

import requests
from hotglue_etl_exceptions import InvalidCredentialsError
from hotglue_singer_sdk.authenticators import OAuthAuthenticator
from hotglue_singer_sdk.helpers._util import utc_now

from tap_workday.client import parse_https_origin

EXPIRES_IN_EPOCH_THRESHOLD = 1_000_000_000
TOKEN_REFRESH_BUFFER_SECONDS = 120


def oauth_token_url(host: str, tenant: str) -> str:
    origin = parse_https_origin(host)
    return f"{origin}/ccx/oauth2/{quote(tenant, safe='')}/token"


def jwt_expiration_epoch(token: str) -> int | None:
    parts = token.split(".")
    if len(parts) != 3:
        return None
    segment = parts[1] + "=" * (-len(parts[1]) % 4)
    try:
        payload = json.loads(base64.urlsafe_b64decode(segment))
    except (ValueError, TypeError):
        return None
    if not isinstance(payload, dict):
        return None
    exp = payload.get("exp")
    if isinstance(exp, bool) or not isinstance(exp, (int, float)):
        return None
    return int(exp)


class WorkdayOAuthAuthenticator(OAuthAuthenticator):
    """Refresh Workday OAuth tokens without logging rotating credentials."""

    @property
    def oauth_request_body(self) -> dict[str, str]:
        config = self._tap._config
        missing = [
            key for key in ("client_id", "client_secret", "refresh_token") if not config.get(key)
        ]
        if missing:
            raise InvalidCredentialsError(
                f"Missing OAuth credentials for token refresh: {', '.join(missing)}"
            )
        return {
            "grant_type": "refresh_token",
            "client_id": config["client_id"],
            "client_secret": config["client_secret"],
            "refresh_token": config["refresh_token"],
        }

    def _config_path(self) -> Path | None:
        raw = self._config_file or self._tap.config_file
        return Path(raw) if raw is not None else None

    def _write_config(self) -> None:
        path = self._config_path()
        if path is not None:
            path.write_text(json.dumps(self._tap._config, indent=2), encoding="utf-8")

    def _resolved_expiration_epoch(self, now_epoch: int) -> int | None:
        config = self._tap._config
        raw_expires_in = config.get("expires_in")
        if raw_expires_in is not None:
            value = int(raw_expires_in)
            return value if value >= EXPIRES_IN_EPOCH_THRESHOLD else now_epoch + value
        token = config.get("access_token")
        return jwt_expiration_epoch(token) if isinstance(token, str) else None

    def is_token_valid(self) -> bool:
        config = self._tap._config
        access_token = config.get("access_token")
        if not isinstance(access_token, str) or not access_token:
            return False

        now_epoch = int(utc_now().timestamp())
        expires_at = self._resolved_expiration_epoch(now_epoch)
        if expires_at is None or expires_at - now_epoch <= TOKEN_REFRESH_BUFFER_SECONDS:
            return False

        self.access_token = access_token
        self.expires_in = expires_at
        if config.get("expires_in") != expires_at:
            config["expires_in"] = expires_at
            self._write_config()
        return True

    def update_access_token_locally(self) -> None:
        body = self.oauth_request_body
        requested_at = utc_now()
        timeout = self._tap._config.get("request_timeout", 120)

        try:
            response = requests.post(
                self.auth_endpoint,
                data=body,
                headers={"Accept": "application/json"},
                timeout=timeout,
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            raise InvalidCredentialsError("Workday OAuth token request failed") from exc

        if not 200 <= response.status_code < 300:
            detail = self._safe_oauth_error_detail(response)
            suffix = f": {detail}" if detail else ""
            raise InvalidCredentialsError(
                f"Workday OAuth refresh failed (HTTP {response.status_code}){suffix}"
            )

        try:
            data = response.json()
        except ValueError as exc:
            raise InvalidCredentialsError("Workday OAuth refresh returned non-JSON body") from exc

        access_token = data.get("access_token") if isinstance(data, dict) else None
        if not isinstance(access_token, str) or not access_token:
            raise InvalidCredentialsError("Workday OAuth refresh response missing access_token")

        now_epoch = int(requested_at.timestamp())
        raw_expires_in = data.get("expires_in")
        if raw_expires_in is not None:
            expires_at: int | None = now_epoch + int(raw_expires_in)
        else:
            expires_at = jwt_expiration_epoch(access_token)

        self.access_token = access_token
        self.expires_in = expires_at
        self.last_refreshed = requested_at

        config = self._tap._config
        config["access_token"] = access_token
        config["expires_in"] = expires_at
        if isinstance(data.get("refresh_token"), str) and data["refresh_token"]:
            config["refresh_token"] = data["refresh_token"]
        self._write_config()

    def _safe_oauth_error_detail(self, response: requests.Response) -> str:
        try:
            payload = response.json()
        except ValueError:
            return ""
        if not isinstance(payload, dict):
            return ""
        parts = [
            str(payload[key])
            for key in ("error", "error_description")
            if isinstance(payload.get(key), str) and payload[key]
        ]
        detail = " - ".join(parts)
        for secret_key in ("client_secret", "refresh_token", "access_token"):
            secret = self._tap._config.get(secret_key)
            if isinstance(secret, str) and secret:
                detail = detail.replace(secret, "[REDACTED]")
        return detail
