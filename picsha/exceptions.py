class PicshaError(Exception):
    """Base exception for Picsha SDK"""
    pass

class PicshaAuthError(PicshaError):
    """Raised when an API Key is invalid or missing"""
    pass

class PicshaAPIError(PicshaError):
    """Raised when the API returns an error response"""
    def __init__(self, message: str, status_code: int = None, details: dict = None):
        super().__init__(f"{message} (HTTP {status_code})")
        self.status_code = status_code
        self.details = details or {}
