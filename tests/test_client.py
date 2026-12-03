import asyncio
import json
import re
from pathlib import Path

import httpx
import pytest

import picsha
from picsha import client as client_module
from picsha.client import AsyncClient, Client
from picsha.exceptions import PicshaAPIError, PicshaAuthError
from picsha.models import Asset, AssetList, SearchResult, UploadResult

ASSET_ID = "550e8400-e29b-41d4-a716-446655440000"

SEARCH_RESPONSE = {
    "results": [
        {
            "id": ASSET_ID,
            "originalName": "beach.jpg",
            "mimeType": "image/jpeg",
            "size": 12345,
            "matchScore": 0.91,
            "tags": None,          # API can return null tags
            # A signed storage URL: it cannot take transformation parameters
            "url": "https://picsha-assets.s3.us-east-1.amazonaws.com/org/user/550e/beach.jpg?X-Amz-Signature=abc",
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

SIGN_RESPONSE = {
    "uploadUrl": "https://picsha-assets.s3.us-east-1.amazonaws.com/org/user/660e/big.raw?X-Amz-Signature=abc",
    "assetId": "660e8400-e29b-41d4-a716-446655440001",
    "key": "org/user/660e/big.raw",
    "method": "PUT",
}


def make_client(handler, **kwargs) -> Client:
    c = Client(api_key="sk_test_dummy", **kwargs)
    c._client = httpx.Client(
        base_url=c.base_url, headers=c.headers, transport=httpx.MockTransport(handler)
    )
    return c


def make_async_client(handler) -> AsyncClient:
    c = AsyncClient(api_key="sk_test_dummy")
    c._client = httpx.AsyncClient(
        base_url=c.base_url, headers=c.headers, transport=httpx.MockTransport(handler)
    )
    return c


def multipart_fields(request: httpx.Request) -> dict:
    """The text fields of a multipart body, by name."""
    body = request.content.decode("latin-1")
    return dict(re.findall(r'name="(\w+)"\r\n\r\n(.*?)\r\n--', body, flags=re.S))


class TestSearch:
    def test_posts_to_search_with_json_body(self):
        calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            return httpx.Response(200, json=SEARCH_RESPONSE)

        c = make_client(handler)
        c.search("sunset beach", mode="ai", limit=10, page=2)

        # The real endpoint is POST /v1/search with a JSON body — not GET /search?q=
        request = calls[0]
        assert request.method == "POST"
        assert request.url.path == "/v1/search"
        assert dict(request.url.params) == {"page": "2", "limit": "10"}
        assert json.loads(request.content) == {"query": "sunset beach", "mode": "ai"}

    def test_leaves_threshold_and_sort_to_the_api_unless_set(self):
        bodies = []

        def handler(request: httpx.Request) -> httpx.Response:
            bodies.append(json.loads(request.content))
            return httpx.Response(200, json=SEARCH_RESPONSE)

        c = make_client(handler)
        c.search("beach")
        c.search("beach", threshold=0.3, sort="added-desc", min_similarity=0.32,
                 filters={"type": "image", "metadata": {"experiment": "alpha"}})

        # 0.2.x always sent threshold=0.6, which overrode the API's own default
        assert "threshold" not in bodies[0] and "sort" not in bodies[0] and "filters" not in bodies[0]
        assert bodies[1]["threshold"] == 0.3
        assert bodies[1]["sort"] == "added-desc"
        assert bodies[1]["minSimilarity"] == 0.32
        assert bodies[1]["filters"] == {"type": "image", "metadata": {"experiment": "alpha"}}

    def test_parses_results_and_pagination(self):
        c = make_client(lambda req: httpx.Response(200, json=SEARCH_RESPONSE))
        result = c.search("beach")

        assert isinstance(result, SearchResult)
        assert len(result.results) == 1
        asset = result.results[0]
        assert asset.id == ASSET_ID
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

    def test_async_search(self):
        async def run():
            async with make_async_client(lambda req: httpx.Response(200, json=SEARCH_RESPONSE)) as c:
                return await c.search("beach")

        result = asyncio.run(run())
        assert result.total_count == 25
        assert result.results[0].generate_url(width=64) == f"https://api.picsha.ai/v1/assets/{ASSET_ID}/render?w=64"


class TestAssets:
    def test_get_asset(self):
        calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            return httpx.Response(200, json={"id": ASSET_ID, "status": "completed", "originalName": "beach.jpg"})

        asset = make_client(handler).get_asset(ASSET_ID)

        assert (calls[0].method, calls[0].url.path) == ("GET", f"/v1/assets/{ASSET_ID}")
        assert asset.status == "completed"
        assert asset.original_filename == "beach.jpg"

    def test_list_assets(self):
        calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            return httpx.Response(200, json={
                "data": [{"id": ASSET_ID}],
                "pagination": {"page": 1, "limit": 20, "total": 41},
            })

        result = make_client(handler).list_assets(type="image", tag="assay:123", metadata={"experiment": "alpha"})

        assert (calls[0].method, calls[0].url.path) == ("GET", "/v1/assets")
        params = dict(calls[0].url.params)
        assert params["page"] == "1" and params["limit"] == "20"
        assert params["type"] == "image" and params["tag"] == "assay:123"
        assert json.loads(params["metadata"]) == {"experiment": "alpha"}
        assert "search" not in params and "status" not in params

        assert isinstance(result, AssetList)
        assert result.assets[0].id == ASSET_ID
        assert result.total_count == 41
        assert result.has_more is True


class TestUpload:
    def test_small_file_is_posted_as_multipart_with_json_fields(self, tmp_path: Path):
        path = tmp_path / "sample 01.heic"
        path.write_bytes(b"not really a heic")
        calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            request.read()
            calls.append(request)
            return httpx.Response(201, json=UPLOAD_RESPONSE)

        result = make_client(handler).upload(
            str(path), tags=["assay:123", "cancer, cells"], metadata={"experiment": "alpha"},
            config={"auto_tag": False}, ephemeral=True,
        )

        request = calls[0]
        assert (request.method, request.url.path) == ("POST", "/v1/assets")
        assert dict(request.url.params) == {"ephemeral": "true"}
        assert request.headers["content-type"].startswith("multipart/form-data")

        # The API parses each field as JSON. 0.2.x sent tags as "a,b", which the
        # API could not parse, so the tags were dropped.
        fields = multipart_fields(request)
        assert json.loads(fields["tags"]) == ["assay:123", "cancer, cells"]
        assert json.loads(fields["metadata"]) == {"experiment": "alpha"}
        assert json.loads(fields["config"]) == {"auto_tag": False}

        body = request.content
        assert b'filename="sample 01.heic"' in body
        assert b"Content-Type: image/heic" in body
        assert b"not really a heic" in body
        # The fields must come before the file: the API only reads those.
        assert body.index(b'name="tags"') < body.index(b'name="file"')

        assert result.id == UPLOAD_RESPONSE["id"]

    def test_large_file_goes_to_storage_with_a_signed_url(self, tmp_path: Path, monkeypatch):
        monkeypatch.setattr(client_module, "DIRECT_UPLOAD_THRESHOLD", 8)
        path = tmp_path / "big.raw"
        path.write_bytes(b"0123456789" * 3)

        api_calls = []

        def api_handler(request: httpx.Request) -> httpx.Response:
            request.read()
            api_calls.append(request)
            if request.url.path == "/v1/upload/sign":
                return httpx.Response(200, json=SIGN_RESPONSE)
            return httpx.Response(201, json=UPLOAD_RESPONSE)

        storage_calls = []

        def storage_handler(request: httpx.Request) -> httpx.Response:
            request.read()
            storage_calls.append(request)
            return httpx.Response(200)

        c = make_client(api_handler)
        c._storage_transport = httpx.MockTransport(storage_handler)
        result = c.upload(str(path), tags=["assay:456"], metadata={"experiment": "beta"}, content_type="image/x-raw")

        # 1. sign
        assert [(r.method, r.url.path) for r in api_calls] == [("POST", "/v1/upload/sign"), ("POST", "/v1/assets")]
        assert json.loads(api_calls[0].content) == {"filename": "big.raw", "contentType": "image/x-raw"}

        # 2. PUT to storage: the bytes, the signed content type, a length, and no API key
        put = storage_calls[0]
        assert put.method == "PUT"
        assert str(put.url) == SIGN_RESPONSE["uploadUrl"]
        assert put.content == b"0123456789" * 3
        assert put.headers["content-type"] == "image/x-raw"
        assert put.headers["content-length"] == "30"
        assert "transfer-encoding" not in put.headers
        assert "authorization" not in put.headers

        # 3. register the key, which finishes the upload
        assert json.loads(api_calls[1].content) == {
            "s3Key": "org/user/660e/big.raw",
            "originalName": "big.raw",
            "tags": ["assay:456"],
            "metadata": {"experiment": "beta"},
        }
        assert result.id == UPLOAD_RESPONSE["id"]

    def test_storage_failure_raises_and_does_not_register(self, tmp_path: Path, monkeypatch):
        monkeypatch.setattr(client_module, "DIRECT_UPLOAD_THRESHOLD", 8)
        path = tmp_path / "big.raw"
        path.write_bytes(b"0123456789")
        paths = []

        def api_handler(request: httpx.Request) -> httpx.Response:
            paths.append(request.url.path)
            return httpx.Response(200, json=SIGN_RESPONSE)

        c = make_client(api_handler)
        c._storage_transport = httpx.MockTransport(lambda req: httpx.Response(403, text="SignatureDoesNotMatch"))

        with pytest.raises(PicshaAPIError) as err:
            c.upload(str(path))
        assert err.value.status_code == 403
        assert paths == ["/v1/upload/sign"]

    def test_async_upload_both_paths(self, tmp_path: Path, monkeypatch):
        small = tmp_path / "small.png"
        small.write_bytes(b"png")
        big = tmp_path / "big.png"
        big.write_bytes(b"0123456789" * 3)
        api_paths, storage_calls = [], []

        def api_handler(request: httpx.Request) -> httpx.Response:
            api_paths.append(request.url.path)
            if request.url.path == "/v1/upload/sign":
                return httpx.Response(200, json=SIGN_RESPONSE)
            return httpx.Response(201, json=UPLOAD_RESPONSE)

        async def storage_handler(request: httpx.Request) -> httpx.Response:
            await request.aread()
            storage_calls.append(request)
            return httpx.Response(200)

        async def run():
            async with make_async_client(api_handler) as c:
                c._storage_transport = httpx.MockTransport(storage_handler)
                await c.upload(str(small), tags=["a"])
                monkeypatch.setattr(client_module, "DIRECT_UPLOAD_THRESHOLD", 8)
                return await c.upload(str(big))

        result = asyncio.run(run())
        assert api_paths == ["/v1/assets", "/v1/upload/sign", "/v1/assets"]
        assert storage_calls[0].content == b"0123456789" * 3
        assert storage_calls[0].headers["content-length"] == "30"
        assert "transfer-encoding" not in storage_calls[0].headers
        assert "authorization" not in storage_calls[0].headers
        assert result.id == UPLOAD_RESPONSE["id"]

    def test_missing_file(self):
        with pytest.raises(FileNotFoundError):
            make_client(lambda req: httpx.Response(500)).upload("/no/such/file.png")

    def test_file_over_the_single_put_limit_is_refused(self, tmp_path: Path, monkeypatch):
        monkeypatch.setattr(client_module, "MAX_UPLOAD_BYTES", 4)
        path = tmp_path / "huge.mov"
        path.write_bytes(b"12345")
        with pytest.raises(ValueError, match="5 GiB"):
            make_client(lambda req: httpx.Response(500)).upload(str(path))


class TestUploadResult:
    def test_parses_real_response_shape(self):
        # POST /v1/assets returns {id, url, message} — no success/asset envelope
        result = UploadResult(**UPLOAD_RESPONSE)
        assert result.id == "660e8400-e29b-41d4-a716-446655440001"
        assert result.message == "Asset uploaded successfully"
        # Documented usage: upload_result.asset.id and .success
        assert result.success is True
        assert result.asset.id == result.id
        assert result.asset.url == result.url


class TestAsset:
    def test_generate_url_builds_a_render_url(self):
        # asset.url is a signed storage URL. 0.2.x appended the parameters to
        # it, which transformed nothing and broke its signature.
        asset = Asset(**SEARCH_RESPONSE["results"][0])
        url = asset.generate_url(width=512, height=512, format="webp")
        assert url == f"https://api.picsha.ai/v1/assets/{ASSET_ID}/render?w=512&h=512&fmt=webp"

    def test_generate_url_accepts_api_names_and_skips_none(self):
        asset = Asset(id="a1")
        url = asset.generate_url(w=512, fmt="jpeg", fit="cover", quality=None, no_enlarge=True)
        assert url == "https://api.picsha.ai/v1/assets/a1/render?w=512&fmt=jpeg&fit=cover&no_enlarge=true"

    def test_generate_url_without_params(self):
        assert Asset(id="a1").generate_url() == "https://api.picsha.ai/v1/assets/a1/render"

    def test_generate_url_uses_the_clients_base_url(self):
        c = make_client(lambda req: httpx.Response(200, json=SEARCH_RESPONSE), base_url="https://picsha.example.test/v1/")
        asset = c.search("beach").results[0]
        assert asset.generate_url(width=64) == f"https://picsha.example.test/v1/assets/{ASSET_ID}/render?w=64"

    def test_upload_result_asset_uses_the_clients_base_url(self, tmp_path: Path):
        path = tmp_path / "a.png"
        path.write_bytes(b"png")
        c = make_client(lambda req: httpx.Response(201, json=UPLOAD_RESPONSE), base_url="https://picsha.example.test/v1")
        url = c.upload(str(path)).asset.generate_url(width=64)
        assert url == f"https://picsha.example.test/v1/assets/{UPLOAD_RESPONSE['id']}/render?w=64"

    def test_extra_fields_preserved(self):
        asset = Asset(id="a1", url="u", aiAnalysis={"summaryShort": "hi"})
        assert asset.model_extra["aiAnalysis"]["summaryShort"] == "hi"


class TestErrors:
    def test_401_raises_auth_error(self):
        c = make_client(lambda req: httpx.Response(401, json={"message": "Unauthorized"}))
        with pytest.raises(PicshaAuthError) as err:
            c.search("beach")
        assert err.value.status_code == 401
        assert err.value.details == {"message": "Unauthorized"}
        assert "HTTP 401" in str(err.value)

    def test_403_raises_auth_error_with_status(self):
        c = make_client(lambda req: httpx.Response(403, json={"message": "x-org-id does not match"}))
        with pytest.raises(PicshaAuthError) as err:
            c.get_asset("someone-elses")
        assert err.value.status_code == 403
        assert err.value.details == {"message": "x-org-id does not match"}

    def test_auth_error_with_non_json_body(self):
        c = make_client(lambda req: httpx.Response(403, text="Forbidden"))
        with pytest.raises(PicshaAuthError) as err:
            c.search("beach")
        assert err.value.status_code == 403
        assert err.value.details == {"text": "Forbidden"}

    def test_missing_key_has_no_status(self, monkeypatch):
        monkeypatch.delenv("PICSHA_API_KEY", raising=False)
        with pytest.raises(PicshaAuthError) as err:
            Client()
        assert err.value.status_code is None
        assert "HTTP" not in str(err.value)

    def test_other_errors_carry_status_and_details(self):
        c = make_client(lambda req: httpx.Response(404, json={"message": "Asset not found"}))
        with pytest.raises(PicshaAPIError) as err:
            c.get_asset("missing")
        assert err.value.status_code == 404
        assert err.value.details == {"message": "Asset not found"}


class TestClient:
    def test_default_timeout_is_generous(self):
        c = Client(api_key="sk_test_dummy")
        assert c.timeout == 60.0
        assert c._client.timeout.read == 60.0

    def test_timeout_override(self):
        c = Client(api_key="sk_test_dummy", timeout=5.0)
        assert c._client.timeout.read == 5.0

    def test_context_manager_closes(self):
        with Client(api_key="sk_test_dummy") as c:
            assert not c._client.is_closed
        assert c._client.is_closed

    def test_version_is_the_same_everywhere(self):
        pyproject = (Path(__file__).parent.parent / "pyproject.toml").read_text()
        declared = re.search(r'^version = "([^"]+)"', pyproject, flags=re.M).group(1)
        assert picsha.__version__ == declared
        assert Client(api_key="sk_test_dummy").headers["User-Agent"] == f"picsha-python-sdk/{declared}"
