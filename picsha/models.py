from typing import List, Optional, Dict, Any
from pydantic import BaseModel, ConfigDict, Field, field_validator

class AssetTransformationOptions(BaseModel):
    width: Optional[int] = None
    height: Optional[int] = None
    format: Optional[str] = None
    quality: Optional[int] = None
    crop: Optional[str] = None

class Asset(BaseModel):
    # API rows carry many more fields (aiAnalysis, s3Key, ...); keep them accessible
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    id: str
    url: Optional[str] = None
    original_filename: Optional[str] = Field(default=None, alias="originalName")
    mime_type: Optional[str] = Field(default=None, alias="mimeType")
    size_bytes: Optional[int] = Field(default=None, alias="size")
    match_score: Optional[float] = Field(default=None, alias="matchScore")
    tags: List[str] = Field(default_factory=list)
    metadata: Dict[str, Any] = Field(default_factory=dict)

    @field_validator("tags", mode="before")
    @classmethod
    def _tags_none_to_empty(cls, v):
        return v if v is not None else []

    @field_validator("metadata", mode="before")
    @classmethod
    def _metadata_none_to_empty(cls, v):
        return v if v is not None else {}

    def generate_url(self, **kwargs) -> str:
        """
        Generate a transformed image URL locally (similar to Cloudinary SDK).
        Example: asset.generate_url(width=512, format="webp")
        """
        if not self.url:
            raise ValueError(f"Asset {self.id} has no delivery URL to transform.")
        from urllib.parse import urlparse, urlencode, urlunparse

        parsed = urlparse(self.url)
        query_params = {}
        if parsed.query:
            # simple parsing just for demo
            pass

        if kwargs:
            query_params.update(kwargs)

        new_query = urlencode(query_params)
        return urlunparse((parsed.scheme, parsed.netloc, parsed.path, parsed.params, new_query, parsed.fragment))

class SearchPagination(BaseModel):
    page: int
    limit: int
    total: int

class SearchResult(BaseModel):
    """Response of POST /v1/search: { results: [...], pagination?: {page, limit, total} }"""
    results: List[Asset] = Field(default_factory=list)
    pagination: Optional[SearchPagination] = None

    # Convenience accessors (kept for backward compatibility with documented usage)
    @property
    def assets(self) -> List[Asset]:
        return self.results

    @property
    def total_count(self) -> int:
        return self.pagination.total if self.pagination else len(self.results)

    @property
    def has_more(self) -> bool:
        if not self.pagination:
            return False
        return self.pagination.page * self.pagination.limit < self.pagination.total

class UploadResult(BaseModel):
    """Response of POST /v1/assets: { id, url, message, cost }"""
    model_config = ConfigDict(extra="allow")

    id: str
    url: Optional[str] = None
    message: Optional[str] = None
    cost: Optional[str] = None

    # Convenience accessors (kept for backward compatibility with documented usage)
    @property
    def success(self) -> bool:
        # Error responses raise PicshaAPIError before parsing; a parsed result is a success
        return True

    @property
    def asset(self) -> Asset:
        return Asset(id=self.id, url=self.url)
