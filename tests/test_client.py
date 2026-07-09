import json

import httpx
import pytest

from picsha import client as client_module
from picsha.client import Client
from picsha.models import Asset, SearchResult, UploadResult

SEARCH_RESPONSE = {
    "results": [
        {
            "id": "550e8400-e29b-41d4-a716-446655440000",
            "originalName": "beach.jpg",
            "mimeType": "image/jpeg",
            "size": 12345,
            "matchScore": 0.91,
            "tags": None,          # API can return null tags
            "url": "https://cdn.picsha.ai/render/550e8400-e29b-41d4-a716-446655440000",
        }
    ],
    "pagination": {"page": 1, "limit": 10, "total": 25},
}

UPLOAD_RESPONSE = {
    "id": "660e8400-e29b-41d4-a716-446655440001",
    "url": "https://picsha-assets.s3.us-east-1.amazonaws.com/org/user/660e/file.png",
    "message": "Asset uploaded successfully",
    "cost": "$0.0050",
}


def make_client(handler) -> Client:
    c = Client(api_key="sk_test_dummy")
    c._client = httpx.Client(
        base_url=c.base_url, headers=c.headers, transport=httpx.MockTransport(handler)
    )
    return c


class TestSearch:
    def test_posts_to_search_with_json_body(self):
        captured = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["method"] = request.method
            captured["path"] = request.url.path
            captured["params"] = dict(request.url.params)
            captured["body"] = json.loads(request.content)
            return httpx.Response(200, json=SEARCH_RESPONSE)

        c = make_client(handler)
        c.search("sunset beach", mode="ai", limit=10, page=2)

        # The real endpoint is POST /v1/search with a JSON body — not GET /search?q=
        assert captured["method"] == "POST"
        assert captured["path"] == "/v1/search"
        assert captured["params"] == {"page": "2", "limit": "10"}
        assert captured["body"]["query"] == "sunset beach"
        assert captured["body"]["mode"] == "ai"
        assert captured["body"]["threshold"] == 0.6
        assert captured["body"]["sort"] == "relevance"

    def test_parses_results_and_pagination(self):
        c = make_client(lambda req: httpx.Response(200, json=SEARCH_RESPONSE))
        result = c.search("beach")

        assert isinstance(result, SearchResult)
        assert len(result.results) == 1
        asset = result.results[0]
        assert asset.id == "550e8400-e29b-41d4-a716-446655440000"
        assert asset.original_filename == "beach.jpg"
        assert asset.mime_type == "image/jpeg"
        assert asset.size_bytes == 12345
        assert asset.match_score == 0.91
        assert asset.tags == []  # null coerced to empty list

    def test_backward_compatible_accessors(self):
        c = make_client(lambda req: httpx.Response(200, json=SEARCH_RESPONSE))
        result = c.search("beach")

        # Documented usage: results.assets / total_count / has_more
        assert result.assets == result.results
        assert result.total_count == 25
        assert result.has_more is True

    def test_no_pagination_block(self):
        c = make_client(lambda req: httpx.Response(200, json={"results": []}))
        result = c.search("nothing")
        assert result.total_count == 0
        assert result.has_more is False


class TestUploadResult:
    def test_parses_real_response_shape(self):
        # POST /v1/assets returns {id, url, message, cost} — no success/asset envelope
        result = UploadResult(**UPLOAD_RESPONSE)
        assert result.id == "660e8400-e29b-41d4-a716-446655440001"
        assert result.message == "Asset uploaded successfully"
        # Documented usage: upload_result.asset.id and .success
        assert result.success is True
        assert result.asset.id == result.id
        assert result.asset.url == result.url


class TestAsset:
    def test_generate_url_appends_params(self):
        asset = Asset(id="a1", url="https://cdn.picsha.ai/render/a1")
        url = asset.generate_url(w=512, fmt="webp")
        assert url.startswith("https://cdn.picsha.ai/render/a1?")
        assert "w=512" in url and "fmt=webp" in url

    def test_generate_url_without_url_raises(self):
        asset = Asset(id="a1")
        with pytest.raises(ValueError):
            asset.generate_url(w=512)

    def test_extra_fields_preserved(self):
        asset = Asset(id="a1", url="u", aiAnalysis={"summaryShort": "hi"})
        assert asset.model_extra["aiAnalysis"]["summaryShort"] == "hi"


class TestTimeout:
    def test_default_timeout_is_generous(self):
        c = Client(api_key="sk_test_dummy")
        assert c.timeout == 60.0
        assert c._client.timeout.read == 60.0

    def test_timeout_override(self):
        c = Client(api_key="sk_test_dummy", timeout=5.0)
        assert c._client.timeout.read == 5.0
