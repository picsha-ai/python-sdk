from typing import List, Optional, Dict, Any
from urllib.parse import urlencode

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator

DEFAULT_BASE_URL = "https://api.picsha.ai/v1"

# Readable keyword names for the delivery parameters. A name that is not listed
# here is sent as given, so the API's own names (w, h, fmt, ...) work too.
_RENDER_PARAM_NAMES = {
    "width": "w",
    "height": "h",
    "format": "fmt",
    "quality": "q",
    "aspect_ratio": "ar",
    "position": "pos",
    "radius": "r",
    "background": "bg",
    "kernel": "k",
    "watermark": "wm",
    "watermark_position": "wm_pos",
}


def _render_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


class Asset(BaseModel):
    # API rows carry many more fields (aiAnalysis, s3Key, ...); keep them accessible
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    id: str
    url: Optional[str] = None
    status: Optional[str] = None
    original_filename: Optional[str] = Field(default=None, alias="originalName")
    mime_type: Optional[str] = Field(default=None, alias="mimeType")
    size_bytes: Optional[int] = Field(default=None, alias="size")
    match_score: Optional[float] = Field(default=None, alias="matchScore")
    tags: List[str] = Field(default_factory=list)
    metadata: Dict[str, Any] = Field(default_factory=dict)

    # The API the asset came from; set by the client so generate_url points at it.
    _base_url: str = PrivateAttr(default=DEFAULT_BASE_URL)

    @field_validator("tags", mode="before")
    @classmethod
    def _tags_none_to_empty(cls, v):
        return v if v is not None else []

    @field_validator("metadata", mode="before")
    @classmethod
    def _metadata_none_to_empty(cls, v):
        return v if v is not None else {}

    def generate_url(self, **params: Any) -> str:
        """
        Build a delivery URL for this asset, transformed on the fly.

            asset.generate_url(width=512, height=512, fit="cover", format="webp")

        Readable names (width, height, format, quality, aspect_ratio, position,
        radius, background, kernel, watermark, watermark_position) are mapped to
        the API's parameter names; any other name is sent as given. Parameters
        set to None are left out.

        The URL is built locally; no request is made. Plain transformations
        (resize, crop, format, watermark) are public. Generative ones (mimi,
        mimi_bg, gen_rem, bg_rem) are refused unless the URL is signed.
        """
        query = {
            _RENDER_PARAM_NAMES.get(name, name): _render_value(value)
            for name, value in params.items()
            if value is not None
        }
        url = f"{self._base_url.rstrip('/')}/assets/{self.id}/render"
        return f"{url}?{urlencode(query)}" if query else url


class Pagination(BaseModel):
    page: int
    limit: int
    total: int


# Kept for backward compatibility: this was the name before AssetList shared it.
SearchPagination = Pagination


class _Page(BaseModel):
    pagination: Optional[Pagination] = None

    def _items(self) -> List[Asset]:
        raise NotImplementedError

    @property
    def total_count(self) -> int:
        return self.pagination.total if self.pagination else len(self._items())

    @property
    def has_more(self) -> bool:
        if not self.pagination:
            return False
        return self.pagination.page * self.pagination.limit < self.pagination.total


class SearchResult(_Page):
    """Response of POST /v1/search: { results: [...], pagination?: {page, limit, total} }"""
    model_config = ConfigDict(extra="allow")

    results: List[Asset] = Field(default_factory=list)

    def _items(self) -> List[Asset]:
        return self.results

    # Convenience accessor (kept for backward compatibility with documented usage)
    @property
    def assets(self) -> List[Asset]:
        return self.results


class AssetList(_Page):
    """Response of GET /v1/assets: { data: [...], pagination: {page, limit, total} }"""
    data: List[Asset] = Field(default_factory=list)

    def _items(self) -> List[Asset]:
        return self.data

    @property
    def assets(self) -> List[Asset]:
        return self.data


class UploadResult(BaseModel):
    """Response of POST /v1/assets: { id, url, message }"""
    model_config = ConfigDict(extra="allow")

    id: str
    url: Optional[str] = None
    message: Optional[str] = None
    cost: Optional[str] = None

    _base_url: str = PrivateAttr(default=DEFAULT_BASE_URL)

    # Convenience accessors (kept for backward compatibility with documented usage)
    @property
    def success(self) -> bool:
        # Error responses raise PicshaAPIError before parsing; a parsed result is a success
        return True

    @property
    def asset(self) -> Asset:
        asset = Asset(id=self.id, url=self.url)
        asset._base_url = self._base_url
        return asset
