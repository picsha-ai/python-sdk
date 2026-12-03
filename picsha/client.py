import json
import mimetypes
import os
from typing import Any, Dict, List, Optional, Tuple

import httpx

from ._version import __version__
from .exceptions import PicshaAuthError, PicshaAPIError
from .models import DEFAULT_BASE_URL, Asset, AssetList, SearchResult, UploadResult

# The API buffers a multipart upload in memory and refuses files over 100 MB.
# Anything larger is sent straight to storage with a signed URL.
DIRECT_UPLOAD_THRESHOLD = 95 * 1024 * 1024

# A signed URL takes one PUT, and storage accepts at most 5 GiB in one PUT.
MAX_UPLOAD_BYTES = 5 * 1024 * 1024 * 1024

_UPLOAD_CHUNK_BYTES = 1024 * 1024

# Formats the standard library does not know by extension.
_EXTRA_MIME_TYPES = {
    ".heic": "image/heic",
    ".heif": "image/heif",
    ".cr2": "image/x-canon-cr2",
    ".nef": "image/x-nikon-nef",
    ".arw": "image/x-sony-arw",
    ".dng": "image/x-adobe-dng",
}


def _guess_content_type(filename: str) -> str:
    extension = os.path.splitext(filename)[1].lower()
    if extension in _EXTRA_MIME_TYPES:
        return _EXTRA_MIME_TYPES[extension]
    return mimetypes.guess_type(filename)[0] or "application/octet-stream"


def _iter_file(path: str):
    with open(path, "rb") as f:
        while True:
            chunk = f.read(_UPLOAD_CHUNK_BYTES)
            if not chunk:
                return
            yield chunk


async def _aiter_file(path: str):
    for chunk in _iter_file(path):
        yield chunk


class BaseClient:
    """Base class for shared client configurations."""
    DEFAULT_BASE_URL = DEFAULT_BASE_URL
    # httpx's default 5s read timeout is too tight for AI-mode search (embedding
    # generation + vector query) and for large uploads.
    DEFAULT_TIMEOUT = 60.0

    def __init__(self, api_key: Optional[str] = None, base_url: Optional[str] = None,
                 timeout: Optional[float] = None):
        self.api_key = api_key or os.environ.get("PICSHA_API_KEY")
        if not self.api_key:
            raise PicshaAuthError("API Key is missing. Pass it to the Client or set PICSHA_API_KEY env var.")

        self.base_url = (base_url or self.DEFAULT_BASE_URL).rstrip("/")
        self.timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        self.headers = {
            "Authorization": f"Bearer {self.api_key}",
            "User-Agent": f"picsha-python-sdk/{__version__}"
        }
        # Transport for the upload to storage; None means httpx's default.
        self._storage_transport = None

    def _storage_timeout(self) -> httpx.Timeout:
        # A large file takes as long as it takes: only connecting is timed.
        return httpx.Timeout(self.timeout, write=None, read=None)

    def _handle_error(self, response: httpx.Response):
        try:
            error_data = response.json()
        except Exception:
            error_data = {"text": response.text}
        if not isinstance(error_data, dict):
            error_data = {"body": error_data}

        if response.status_code in (401, 403):
            raise PicshaAuthError(
                "Unauthorized. Invalid API key or insufficient permissions.",
                status_code=response.status_code, details=error_data,
            )

        raise PicshaAPIError(f"API Request Failed to {response.url.path}", status_code=response.status_code, details=error_data)

    # --- Request building, shared by the sync and async clients ---

    def _search_request(self, query: str, mode: str, limit: int, page: int,
                        threshold: Optional[float], sort: Optional[str],
                        filters: Optional[Dict[str, Any]],
                        min_similarity: Optional[float]) -> Dict[str, Any]:
        body: Dict[str, Any] = {"query": query, "mode": mode}
        # Left out unless set, so the API applies its own defaults.
        if threshold is not None:
            body["threshold"] = threshold
        if min_similarity is not None:
            body["minSimilarity"] = min_similarity
        if sort is not None:
            body["sort"] = sort
        if filters:
            body["filters"] = filters
        return {"params": {"page": page, "limit": limit}, "json": body}

    def _list_params(self, page: int, limit: int, type: Optional[str], tag: Optional[str],
                     search: Optional[str], status: Optional[str],
                     metadata: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        params: Dict[str, Any] = {"page": page, "limit": limit}
        for name, value in (("type", type), ("tag", tag), ("search", search), ("status", status)):
            if value is not None:
                params[name] = value
        if metadata:
            params["metadata"] = json.dumps(metadata)
        return params

    def _upload_plan(self, file_path: str, content_type: Optional[str]) -> Tuple[str, str, int]:
        if not os.path.exists(file_path):
            raise FileNotFoundError(f"File not found: {file_path}")
        filename = os.path.basename(file_path)
        size = os.path.getsize(file_path)
        if size > MAX_UPLOAD_BYTES:
            raise ValueError(
                f"{filename} is {size} bytes; this client uploads files up to {MAX_UPLOAD_BYTES} bytes (5 GiB). "
                "Use a resumable (tus) or multipart upload for larger files."
            )
        return filename, content_type or _guess_content_type(filename), size

    @staticmethod
    def _upload_query(ephemeral: bool) -> Dict[str, str]:
        return {"ephemeral": "true"} if ephemeral else {}

    @staticmethod
    def _multipart_fields(tags: Optional[List[str]], metadata: Optional[Dict[str, Any]],
                          config: Optional[Dict[str, Any]]) -> Dict[str, str]:
        # The API reads each of these fields as JSON.
        fields: Dict[str, str] = {}
        if tags:
            fields["tags"] = json.dumps(list(tags))
        if metadata:
            fields["metadata"] = json.dumps(metadata)
        if config:
            fields["config"] = json.dumps(config)
        return fields

    @staticmethod
    def _register_body(s3_key: str, filename: str, tags: Optional[List[str]],
                       metadata: Optional[Dict[str, Any]],
                       config: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        body: Dict[str, Any] = {"s3Key": s3_key, "originalName": filename}
        if tags:
            body["tags"] = list(tags)
        if metadata:
            body["metadata"] = metadata
        if config:
            body["config"] = config
        return body

    @staticmethod
    def _check_storage_response(response: httpx.Response) -> None:
        if not response.is_success:
            raise PicshaAPIError(
                "Upload to storage failed", status_code=response.status_code,
                details={"text": response.text},
            )

    # --- Response parsing ---

    def _own(self, item):
        item._base_url = self.base_url
        return item

    def _search_result(self, data: Dict[str, Any]) -> SearchResult:
        result = SearchResult(**data)
        for asset in result.results:
            self._own(asset)
        return result

    def _asset_list(self, data: Dict[str, Any]) -> AssetList:
        result = AssetList(**data)
        for asset in result.data:
            self._own(asset)
        return result


class Client(BaseClient):
    """Synchronous client for interacting with the Picsha AI API."""

    def __init__(self, api_key: Optional[str] = None, base_url: Optional[str] = None,
                 timeout: Optional[float] = None):
        super().__init__(api_key, base_url, timeout)
        self._client = httpx.Client(base_url=self.base_url, headers=self.headers, timeout=self.timeout)

    def _request(self, method: str, path: str, **kwargs) -> Any:
        response = self._client.request(method, path, **kwargs)
        if not response.is_success:
            self._handle_error(response)
        return response.json()

    def search(self, query: str, mode: str = "ai", limit: int = 10, page: int = 1,
               threshold: Optional[float] = None, sort: Optional[str] = None,
               filters: Optional[Dict[str, Any]] = None,
               min_similarity: Optional[float] = None) -> SearchResult:
        """Search assets via POST /v1/search.

        mode: "ai" (meaning and words) or "standard" (words in names, tags and metadata).
        filters: narrows the scope, e.g. {"type": "image", "metadata": {"experiment": "alpha"}}.
        sort: "relevance" (default), "added-desc", "added-asc", "created-desc", "created-asc",
            "name-asc" or "name-desc".
        threshold, min_similarity, sort: the API's defaults apply when left as None.
        """
        data = self._request(
            "POST", "search",
            **self._search_request(query, mode, limit, page, threshold, sort, filters, min_similarity),
        )
        return self._search_result(data)

    def get_asset(self, asset_id: str) -> Asset:
        """Fetch one asset via GET /v1/assets/{id}; its `status` shows whether analysis has finished."""
        return self._own(Asset(**self._request("GET", f"assets/{asset_id}")))

    def list_assets(self, page: int = 1, limit: int = 20, type: Optional[str] = None,
                    tag: Optional[str] = None, search: Optional[str] = None,
                    status: Optional[str] = None,
                    metadata: Optional[Dict[str, Any]] = None) -> AssetList:
        """List assets via GET /v1/assets, newest first. `limit` is at most 100."""
        data = self._request("GET", "assets", params=self._list_params(page, limit, type, tag, search, status, metadata))
        return self._asset_list(data)

    def upload(self, file_path: str, tags: Optional[List[str]] = None, metadata: Optional[Dict[str, Any]] = None,
               ephemeral: bool = False, config: Optional[Dict[str, Any]] = None,
               content_type: Optional[str] = None) -> UploadResult:
        """Upload a local file as a new asset.

        Files up to 95 MB go through the API. Larger files (up to 5 GiB) are
        sent straight to storage with a signed URL. Analysis runs in the
        background afterwards; poll get_asset(result.id) for its status.
        """
        filename, content_type, size = self._upload_plan(file_path, content_type)
        params = self._upload_query(ephemeral)

        if size <= DIRECT_UPLOAD_THRESHOLD:
            with open(file_path, "rb") as f:
                data = self._request(
                    "POST", "assets", params=params,
                    data=self._multipart_fields(tags, metadata, config),
                    files={"file": (filename, f, content_type)},
                )
            return self._own(UploadResult(**data))

        signed = self._request("POST", "upload/sign", json={"filename": filename, "contentType": content_type})
        # The signed URL carries its own authorization: no API key is sent to storage.
        with httpx.Client(timeout=self._storage_timeout(), transport=self._storage_transport) as storage:
            response = storage.put(
                signed["uploadUrl"], content=_iter_file(file_path),
                headers={"Content-Type": content_type, "Content-Length": str(size)},
            )
        self._check_storage_response(response)
        data = self._request(
            "POST", "assets", params=params,
            json=self._register_body(signed["key"], filename, tags, metadata, config),
        )
        return self._own(UploadResult(**data))

    def close(self):
        """Close the underlying httpx client."""
        self._client.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()


class AsyncClient(BaseClient):
    """Asynchronous client for interacting with the Picsha AI API."""

    def __init__(self, api_key: Optional[str] = None, base_url: Optional[str] = None,
                 timeout: Optional[float] = None):
        super().__init__(api_key, base_url, timeout)
        self._client = httpx.AsyncClient(base_url=self.base_url, headers=self.headers, timeout=self.timeout)

    async def _request(self, method: str, path: str, **kwargs) -> Any:
        response = await self._client.request(method, path, **kwargs)
        if not response.is_success:
            self._handle_error(response)
        return response.json()

    async def search(self, query: str, mode: str = "ai", limit: int = 10, page: int = 1,
                     threshold: Optional[float] = None, sort: Optional[str] = None,
                     filters: Optional[Dict[str, Any]] = None,
                     min_similarity: Optional[float] = None) -> SearchResult:
        """Search assets via POST /v1/search. See Client.search."""
        data = await self._request(
            "POST", "search",
            **self._search_request(query, mode, limit, page, threshold, sort, filters, min_similarity),
        )
        return self._search_result(data)

    async def get_asset(self, asset_id: str) -> Asset:
        """Fetch one asset via GET /v1/assets/{id}. See Client.get_asset."""
        return self._own(Asset(**await self._request("GET", f"assets/{asset_id}")))

    async def list_assets(self, page: int = 1, limit: int = 20, type: Optional[str] = None,
                          tag: Optional[str] = None, search: Optional[str] = None,
                          status: Optional[str] = None,
                          metadata: Optional[Dict[str, Any]] = None) -> AssetList:
        """List assets via GET /v1/assets. See Client.list_assets."""
        data = await self._request("GET", "assets", params=self._list_params(page, limit, type, tag, search, status, metadata))
        return self._asset_list(data)

    async def upload(self, file_path: str, tags: Optional[List[str]] = None, metadata: Optional[Dict[str, Any]] = None,
                     ephemeral: bool = False, config: Optional[Dict[str, Any]] = None,
                     content_type: Optional[str] = None) -> UploadResult:
        """Upload a local file as a new asset. See Client.upload."""
        filename, content_type, size = self._upload_plan(file_path, content_type)
        params = self._upload_query(ephemeral)

        if size <= DIRECT_UPLOAD_THRESHOLD:
            with open(file_path, "rb") as f:
                file_bytes = f.read()
            data = await self._request(
                "POST", "assets", params=params,
                data=self._multipart_fields(tags, metadata, config),
                files={"file": (filename, file_bytes, content_type)},
            )
            return self._own(UploadResult(**data))

        signed = await self._request("POST", "upload/sign", json={"filename": filename, "contentType": content_type})
        # The signed URL carries its own authorization: no API key is sent to storage.
        async with httpx.AsyncClient(timeout=self._storage_timeout(), transport=self._storage_transport) as storage:
            response = await storage.put(
                signed["uploadUrl"], content=_aiter_file(file_path),
                headers={"Content-Type": content_type, "Content-Length": str(size)},
            )
        self._check_storage_response(response)
        data = await self._request(
            "POST", "assets", params=params,
            json=self._register_body(signed["key"], filename, tags, metadata, config),
        )
        return self._own(UploadResult(**data))

    async def close(self):
        """Close the underlying async httpx client."""
        await self._client.aclose()

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.close()
