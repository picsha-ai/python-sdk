import os
import httpx
from typing import Optional, List, Dict, Any

from .exceptions import PicshaAuthError, PicshaAPIError
from .models import Asset, SearchResult, UploadResult

class BaseClient:
    """Base class for shared client configurations."""
    DEFAULT_BASE_URL = "https://api.picsha.ai/v1"
    # httpx's default 5s read timeout is too tight for AI-mode search (embedding
    # generation + vector query) and for large uploads.
    DEFAULT_TIMEOUT = 60.0

    def __init__(self, api_key: Optional[str] = None, base_url: Optional[str] = None,
                 timeout: Optional[float] = None):
        self.api_key = api_key or os.environ.get("PICSHA_API_KEY")
        if not self.api_key:
            raise PicshaAuthError("API Key is missing. Pass it to the Client or set PICSHA_API_KEY env var.")

        self.base_url = base_url or self.DEFAULT_BASE_URL
        self.timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        self.headers = {
            "Authorization": f"Bearer {self.api_key}",
            "User-Agent": "picsha-python-sdk/0.2.1"
        }

    def _handle_error(self, response: httpx.Response):
        if response.status_code in (401, 403):
            raise PicshaAuthError("Unauthorized. Invalid API key or insufficient permissions.")
        
        try:
            error_data = response.json()
        except Exception:
            error_data = {"text": response.text}
        raise PicshaAPIError(f"API Request Failed to {response.url.path}", status_code=response.status_code, details=error_data)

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
               threshold: float = 0.6, sort: str = "relevance") -> SearchResult:
        """Search assets via POST /v1/search.

        mode: "ai" (hybrid semantic vector search) or "standard" (keyword/tag match).
        """
        data = self._request(
            "POST", "search",
            params={"page": page, "limit": limit},
            json={"query": query, "mode": mode, "threshold": threshold, "sort": sort},
        )
        return SearchResult(**data)

    def upload(self, file_path: str, tags: Optional[List[str]] = None, metadata: Optional[Dict[str, Any]] = None, ephemeral: bool = False, config: Optional[Dict[str, Any]] = None) -> UploadResult:
        if not os.path.exists(file_path):
            raise FileNotFoundError(f"File not found: {file_path}")
            
        filename = os.path.basename(file_path)
        data = {}
        if tags:
            data["tags"] = ",".join(tags) 
        if metadata:
            import json
            data["metadata"] = json.dumps(metadata)
        if config:
            import json
            data["config"] = json.dumps(config)
            
        params = {}
        if ephemeral:
            params["ephemeral"] = "true"
            
        with open(file_path, "rb") as f:
            files = {"file": (filename, f)}
            response_data = self._request("POST", "assets", params=params, data=data, files=files)
            
        return UploadResult(**response_data)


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
                     threshold: float = 0.6, sort: str = "relevance") -> SearchResult:
        """Search assets via POST /v1/search.

        mode: "ai" (hybrid semantic vector search) or "standard" (keyword/tag match).
        """
        data = await self._request(
            "POST", "search",
            params={"page": page, "limit": limit},
            json={"query": query, "mode": mode, "threshold": threshold, "sort": sort},
        )
        return SearchResult(**data)

    async def upload(self, file_path: str, tags: Optional[List[str]] = None, metadata: Optional[Dict[str, Any]] = None, ephemeral: bool = False, config: Optional[Dict[str, Any]] = None) -> UploadResult:
        if not os.path.exists(file_path):
            raise FileNotFoundError(f"File not found: {file_path}")
            
        filename = os.path.basename(file_path)
        data = {}
        if tags:
            data["tags"] = ",".join(tags) 
        if metadata:
            import json
            data["metadata"] = json.dumps(metadata)
        if config:
            import json
            data["config"] = json.dumps(config)
            
        params = {}
        if ephemeral:
            params["ephemeral"] = "true"
            
        with open(file_path, "rb") as f:
            # We read bytes into memory for V1 async simplified uploads via httpx
            file_bytes = f.read()
            
        files = {"file": (filename, file_bytes)}
        response_data = await self._request("POST", "assets", params=params, data=data, files=files)
            
        return UploadResult(**response_data)

    async def close(self):
        """Close the underlying async httpx client."""
        await self._client.aclose()
        
    async def __aenter__(self):
        return self
        
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.close()
