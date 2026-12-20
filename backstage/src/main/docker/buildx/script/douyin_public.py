"""Resolve public Douyin videos without forwarding an account cookie.

Only return the fields needed by StreamVault. Albums and unsupported responses
are left to the existing authenticated F2 implementation.
"""
import asyncio
import re
from urllib.parse import urlsplit

_DY_MOBILE = ("Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36")
_DY_DESKTOP = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
               "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36 Edg/130.0.0.0")


def _media_links(field, suffix):
    """Keep HTTPS links on known media hosts. The Java downloader forwards cookies."""
    if not isinstance(field, dict) or not isinstance(field.get("url_list"), list):
        return []
    links = []
    for url in field["url_list"]:
        if not isinstance(url, str) or not url.startswith("https://"):
            continue
        if re.search(r'[\s\x00-\x1f\\]', url):
            continue
        try:
            p = urlsplit(url)
        except ValueError:
            continue
        if not re.fullmatch(r"[a-zA-Z0-9.-]+", p.netloc) or not (p.hostname or "").endswith(suffix):
            continue
        if url not in links:
            links.append(url)
    return links


def _public_detail(item, video_id):
    if not isinstance(item, dict) or str(item.get("aweme_id")) != video_id:
        return None
    status = item.get("status") or {}
    if item.get("images") or status.get("is_private") or status.get("is_delete"):
        return None
    if status.get("private_status", 0) not in (0, "0") or status.get("allow_share") is False:
        return None
    author = item.get("author") or {}
    video = item.get("video") or {}
    plays = _media_links(video.get("play_addr"), ".douyinvod.com")
    covers = _media_links(video.get("cover"), ".douyinpic.com")
    avatars = _media_links(author.get("avatar_thumb"), ".douyinpic.com")
    # A missing cover or avatar would fail the optional NFO workflow.
    if not plays or not covers or not avatars:
        return None
    uid = str(author.get("sec_uid") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", uid):
        return None
    metadata = {k: author[k] for k in ("uid", "unique_id", "signature") if isinstance(author.get(k), str)}
    metadata["sec_uid"] = uid
    metadata["nickname"] = re.sub(r'[\x00-\x1f/\\:*?"<>|]', "_", str(author.get("nickname") or uid))[:60]
    metadata["avatar_thumb"] = {"url_list": avatars[:1]}
    return {
        "aweme_id": video_id, "desc": str(item.get("desc") or video_id),
        "author": metadata, "create_time": int(item["create_time"]),
        "video": {"play_addr": {"url_list": plays}, "cover": {"url_list": covers[:1]}},
    }


async def _resolve(video_id, httpx):
    async with httpx.AsyncClient(timeout=httpx.Timeout(7, connect=4),
                                 follow_redirects=False, trust_env=False) as client:
        response = await client.get(
            "https://api.amemv.com/aweme/v1/aweme/detail/",
            params={"aweme_id": video_id, "aid": "6383", "device_platform": "web",
                    "version_code": "190500", "version_name": "19.5.0"},
            headers={"User-Agent": _DY_MOBILE, "Accept": "application/json, text/plain, */*"})
        if response.status_code != 200:
            return None
        payload = response.json()
        if payload.get("status_code", 0) not in (0, "0"):
            return None
        record = _public_detail(payload.get("aweme_detail"), video_id)
        if not record:
            return None
        headers = {"User-Agent": _DY_DESKTOP, "Referer": "https://www.douyin.com/",
                   "Range": "bytes=0-63", "Accept-Encoding": "identity"}
        # Verify one MP4 header before choosing the URL that Java will use.
        for candidate in record["video"]["play_addr"]["url_list"][:3]:
            try:
                async with client.stream("GET", candidate, headers=headers) as sample:
                    if sample.status_code not in (200, 206):
                        continue
                    head = await anext(sample.aiter_raw(64), b"")
                    if head[4:8] == b"ftyp":
                        record["video"]["play_addr"]["url_list"] = [candidate]
                        return record
            except httpx.HTTPError:
                continue
    return None


async def public_video_detail(video_id):
    if not re.fullmatch(r"[0-9]{15,22}", video_id):
        return None
    import httpx  # Installed with F2 in the worker image.
    try:
        return await asyncio.wait_for(_resolve(video_id, httpx), timeout=18)
    except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError,
            asyncio.TimeoutError, OverflowError, OSError):
        return None
