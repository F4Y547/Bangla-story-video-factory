"""Optional, official-API Veo video generation adapter.

This is separate from Google Flow manual mode on purpose. Nothing here is used
by default, the SDK is an optional dependency, and no request is made unless the
user supplies official credentials and explicitly selects ``veo`` mode.
"""
from .base import VeoError, VeoJob, VeoProvider, VideoRequest, get_veo

__all__ = ["VeoError", "VeoJob", "VeoProvider", "VideoRequest", "get_veo"]
