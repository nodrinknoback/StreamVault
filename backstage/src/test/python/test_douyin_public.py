import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "main/docker/buildx/script"))
from douyin_public import _media_links, _public_detail, public_video_detail


VIDEO_ID = "1234567890123456789"
PLAY = "https://v1.douyinvod.com/video"
COVER = "https://p1.douyinpic.com/cover"


def detail():
    return {
        "aweme_id": VIDEO_ID, "desc": "caption", "create_time": 1700000000,
        "author": {"uid": "42", "sec_uid": "MS4-author", "nickname": "a/b",
                   "avatar_thumb": {"url_list": [COVER]}, "unrelated": "discard"},
        "video": {"cover": {"url_list": [COVER]},
                  "play_addr": {"url_list": [PLAY, PLAY + "2"]}},
    }


class PublicVideoTest(unittest.IsolatedAsyncioTestCase):
    def test_only_matching_public_video_with_known_hosts(self):
        for fields in ({"aweme_id": "wrong"}, {"images": [{}]}, {"status": {"is_private": 1}},
                       {"status": {"is_delete": True}}, {"status": {"private_status": 1}},
                       {"status": {"allow_share": False}}, {"video": {}}, {"author": {}}):
            with self.subTest(fields=fields):
                self.assertIsNone(_public_detail({**detail(), **fields}, VIDEO_ID))
        urls = ["https://v.douyinvod.com.invalid/video", "https://evildouyinvod.com/video",
                "https://[broken", "http://v.douyinvod.com/video", "https://user@v.douyinvod.com/video",
                "https://other.test\\@v.douyinvod.com/video", PLAY, PLAY]
        self.assertEqual([PLAY], _media_links({"url_list": urls}, ".douyinvod.com"))

    async def test_skips_html_and_keeps_only_verified_media_without_authentication(self):
        async def chunks(value):
            yield value

        def stream(header):
            response = mock.Mock(status_code=206)
            response.aiter_raw.return_value = chunks(header)
            context = mock.MagicMock()
            context.__aenter__.return_value = response
            return context

        client = mock.MagicMock()
        client.get = mock.AsyncMock(return_value=mock.Mock(status_code=200, json=lambda: {"aweme_detail": detail()}))
        client.stream.side_effect = [stream(b"<html>"), stream(b"0000ftypisom")]
        httpx = types.SimpleNamespace(AsyncClient=mock.MagicMock(), Timeout=mock.Mock(), HTTPError=OSError)
        httpx.AsyncClient.return_value.__aenter__.return_value = client
        with mock.patch.dict(sys.modules, httpx=httpx):
            result = await public_video_detail(VIDEO_ID)
        self.assertEqual([PLAY + "2"], result["video"]["play_addr"]["url_list"])
        self.assertEqual("MS4-author", result["author"]["sec_uid"])
        self.assertNotIn("unrelated", result["author"])
        self.assertFalse(httpx.AsyncClient.call_args.kwargs["follow_redirects"])
        self.assertNotIn("cookies", httpx.AsyncClient.call_args.kwargs)
        for call in [client.get.call_args, *client.stream.call_args_list]:
            self.assertNotIn("cookie", {k.lower() for k in call.kwargs["headers"]})
