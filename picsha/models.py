from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field

class AssetTransformationOptions(BaseModel):
    width: Optional[int] = None
    height: Optional[int] = None
    format: Optional[str] = None
    quality: Optional[int] = None
    crop: Optional[str] = None

class Asset(BaseModel):
    id: str
    url: str
    original_filename: Optional[str] = None
    mime_type: Optional[str] = None
    size_bytes: Optional[int] = None
    tags: List[str] = Field(default_factory=list)
    metadata: Dict[str, Any] = Field(default_factory=dict)
    
    def generate_url(self, **kwargs) -> str:
        """
        Generate a transformed image URL locally (similar to Cloudinary SDK).
        Example: asset.generate_url(width=512, format="webp")
        """
        # A simple naive implementation, but matches a CDN proxy approach
        # For Picsha, we might pass params as query string to our delivery pipeline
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

class SearchResult(BaseModel):
    assets: List[Asset]
    total_count: int
    has_more: bool

class UploadResult(BaseModel):
    success: bool
    asset: Optional[Asset] = None
    message: Optional[str] = None
