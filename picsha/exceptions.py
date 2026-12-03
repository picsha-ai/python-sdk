from typing import Optional


class PicshaError(Exception):
    """Base exception for Picsha SDK"""
    pass


class PicshaAuthError(PicshaError):
    """
    Raised when an API key is missing, invalid, or lacks access.

    status_code is 401 or 403 when the API refused the request, and None when
    no request was made (no key was given to the client).
    """
    def __init__(self, message: str, status_code: Optional[int] = None, details: Optional[dict] = None):
        super().__init__(f"{message} (HTTP {status_code})" if status_code is not None else message)
        self.status_code = status_code
        self.details = details or {}


class PicshaAPIError(PicshaError):
    """Raised when the API returns an error response"""
    def __init__(self, message: str, status_code: Optional[int] = None, details: Optional[dict] = None):
        super().__init__(f"{message} (HTTP {status_code})")
        self.status_code = status_code
        self.details = details or {}
