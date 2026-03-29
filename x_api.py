# -*- coding: utf-8 -*-
import base64
import logging
import time
from typing import Dict, List, Optional

import requests
try:
    from requests_oauthlib import OAuth1
except Exception:
    OAuth1 = None

logger = logging.getLogger("rss-mod-bot")


class XApiError(RuntimeError):
    pass


class XPublisher:
    def __init__(
        self,
        *,
        api_base_url: str,
        token_url: str,
        client_id: str = "",
        client_secret: str = "",
        access_token: str = "",
        refresh_token: str = "",
        oauth1_consumer_key: str = "",
        oauth1_consumer_secret: str = "",
        oauth1_access_token: str = "",
        oauth1_access_token_secret: str = "",
        media_upload_url: str = "",
        timeout_seconds: int = 20,
    ) -> None:
        self.api_base_url = (api_base_url or "https://api.x.com").rstrip("/")
        self.token_url = (token_url or f"{self.api_base_url}/2/oauth2/token").strip()
        self.client_id = (client_id or "").strip()
        self.client_secret = (client_secret or "").strip()
        self.access_token = (access_token or "").strip()
        self.refresh_token = (refresh_token or "").strip()
        self.oauth1_consumer_key = (oauth1_consumer_key or "").strip()
        self.oauth1_consumer_secret = (oauth1_consumer_secret or "").strip()
        self.oauth1_access_token = (oauth1_access_token or "").strip()
        self.oauth1_access_token_secret = (oauth1_access_token_secret or "").strip()
        self.media_upload_url = (
            media_upload_url or "https://upload.twitter.com/1.1/media/upload.json"
        ).strip()
        self.timeout_seconds = max(5, int(timeout_seconds or 20))
        self._access_token_expire_ts = 0.0

    def has_oauth1_user_context(self) -> bool:
        return bool(
            self.oauth1_consumer_key
            and self.oauth1_consumer_secret
            and self.oauth1_access_token
            and self.oauth1_access_token_secret
        )

    def _oauth1_auth(self):
        if OAuth1 is None:
            raise XApiError("requests-oauthlib is required for X OAuth1 mode")
        return OAuth1(
            self.oauth1_consumer_key,
            client_secret=self.oauth1_consumer_secret,
            resource_owner_key=self.oauth1_access_token,
            resource_owner_secret=self.oauth1_access_token_secret,
        )

    def _refresh_access_token(self) -> str:
        if not self.client_id or not self.refresh_token:
            raise XApiError("X OAuth refresh is not configured (client_id/refresh_token missing)")
        data = {
            "grant_type": "refresh_token",
            "refresh_token": self.refresh_token,
            "client_id": self.client_id,
        }
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
        }
        if self.client_secret:
            basic = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode("utf-8")).decode("ascii")
            headers["Authorization"] = f"Basic {basic}"
        resp = requests.post(
            self.token_url,
            data=data,
            headers=headers,
            timeout=self.timeout_seconds,
        )
        if resp.status_code >= 400:
            raise XApiError(f"X token refresh failed: {resp.status_code} {resp.text[:400]}")
        payload = resp.json() if resp.content else {}
        token = (payload.get("access_token") or "").strip()
        if not token:
            raise XApiError("X token refresh returned empty access_token")
        self.access_token = token
        new_refresh = (payload.get("refresh_token") or "").strip()
        if new_refresh:
            self.refresh_token = new_refresh
        expires_in = int(payload.get("expires_in") or 0)
        if expires_in > 0:
            self._access_token_expire_ts = time.time() + max(30, expires_in - 60)
        else:
            self._access_token_expire_ts = 0.0
        logger.info("x_api: access token refreshed")
        return self.access_token

    def _current_access_token(self) -> str:
        if self.access_token:
            if self._access_token_expire_ts <= 0 or time.time() < self._access_token_expire_ts:
                return self.access_token
        if self.client_id and self.refresh_token:
            return self._refresh_access_token()
        if self.access_token:
            return self.access_token
        raise XApiError("X access token is not configured")

    def create_post(
        self,
        text: str,
        reply_to_tweet_id: str = "",
        media_ids: Optional[List[str]] = None,
        reply_settings: str = "",
    ) -> str:
        body = (text or "").strip()
        if not body:
            raise XApiError("X post text is empty")
        url = f"{self.api_base_url}/2/tweets"
        payload = {"text": body}
        reply_to = str(reply_to_tweet_id or "").strip()
        if reply_to:
            payload["reply"] = {"in_reply_to_tweet_id": reply_to}
        media = []
        for mid in media_ids or []:
            token = str(mid or "").strip()
            if token:
                media.append(token)
        if media:
            payload["media"] = {"media_ids": media}
        settings_raw = (reply_settings or "").strip()
        settings = settings_raw.lower()
        if settings in {"mentionedusers", "following", "subscribers", "verified"}:
            # Keep API enum casing expected by X v2.
            payload["reply_settings"] = "mentionedUsers" if settings == "mentionedusers" else settings
        if self.has_oauth1_user_context():
            auth = self._oauth1_auth()
            resp = requests.post(
                url,
                json=payload,
                auth=auth,
                timeout=self.timeout_seconds,
            )
            if resp.status_code >= 400:
                raise XApiError(f"X create post failed (oauth1): {resp.status_code} {resp.text[:400]}")
            data = resp.json() if resp.content else {}
            post_id = str((data.get("data") or {}).get("id") or "").strip()
            if not post_id:
                raise XApiError("X create post response has no id")
            return post_id
        token = self._current_access_token()
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }
        resp = requests.post(
            url,
            json=payload,
            headers=headers,
            timeout=self.timeout_seconds,
        )
        if resp.status_code in (401, 403) and self.client_id and self.refresh_token:
            token = self._refresh_access_token()
            headers["Authorization"] = f"Bearer {token}"
            resp = requests.post(
                url,
                json=payload,
                headers=headers,
                timeout=self.timeout_seconds,
            )
        if resp.status_code >= 400:
            raise XApiError(f"X create post failed: {resp.status_code} {resp.text[:400]}")
        data = resp.json() if resp.content else {}
        post_id = str((data.get("data") or {}).get("id") or "").strip()
        if not post_id:
            raise XApiError("X create post response has no id")
        return post_id

    def upload_media_file(self, file_path: str) -> str:
        if not self.has_oauth1_user_context():
            raise XApiError("X media upload requires OAuth1 user context")
        path = (file_path or "").strip()
        if not path:
            raise XApiError("X media upload path is empty")
        try:
            with open(path, "rb") as fh:
                resp = requests.post(
                    self.media_upload_url,
                    files={"media": fh},
                    auth=self._oauth1_auth(),
                    timeout=self.timeout_seconds,
                )
        except FileNotFoundError:
            raise XApiError(f"X media upload file not found: {path}")
        except Exception as e:
            raise XApiError(f"X media upload failed: {e}")
        if resp.status_code >= 400:
            raise XApiError(f"X media upload failed: {resp.status_code} {resp.text[:400]}")
        payload = resp.json() if resp.content else {}
        media_id = str(payload.get("media_id_string") or payload.get("media_id") or "").strip()
        if not media_id:
            raise XApiError("X media upload response has no media id")
        return media_id

    def get_posts_metrics(self, post_ids: List[str]) -> Dict[str, dict]:
        ids = []
        seen = set()
        for raw in post_ids or []:
            tid = str(raw or "").strip()
            if not tid or tid in seen:
                continue
            seen.add(tid)
            ids.append(tid)
        if not ids:
            return {}
        if len(ids) > 100:
            ids = ids[:100]

        url = f"{self.api_base_url}/2/tweets"
        params = {
            "ids": ",".join(ids),
            "tweet.fields": "created_at,public_metrics,organic_metrics,non_public_metrics",
        }

        if self.has_oauth1_user_context():
            resp = requests.get(
                url,
                params=params,
                auth=self._oauth1_auth(),
                timeout=self.timeout_seconds,
            )
            if resp.status_code >= 400:
                raise XApiError(f"X get metrics failed (oauth1): {resp.status_code} {resp.text[:400]}")
            payload = resp.json() if resp.content else {}
            out = {}
            for item in payload.get("data") or []:
                tid = str((item or {}).get("id") or "").strip()
                if tid:
                    out[tid] = item
            return out

        token = self._current_access_token()
        headers = {"Authorization": f"Bearer {token}"}
        resp = requests.get(
            url,
            params=params,
            headers=headers,
            timeout=self.timeout_seconds,
        )
        if resp.status_code in (401, 403) and self.client_id and self.refresh_token:
            token = self._refresh_access_token()
            headers["Authorization"] = f"Bearer {token}"
            resp = requests.get(
                url,
                params=params,
                headers=headers,
                timeout=self.timeout_seconds,
            )
        if resp.status_code >= 400:
            raise XApiError(f"X get metrics failed: {resp.status_code} {resp.text[:400]}")
        payload = resp.json() if resp.content else {}
        out = {}
        for item in payload.get("data") or []:
            tid = str((item or {}).get("id") or "").strip()
            if tid:
                out[tid] = item
        return out
