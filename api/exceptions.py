"""
Custom exception handling for clean, consistent error responses.
"""
import logging
from rest_framework.views import exception_handler
from rest_framework.response import Response
from rest_framework import status

from .routing import RoutingError

logger = logging.getLogger(__name__)


def custom_exception_handler(exc, context):
    """
    Returns a consistent JSON error envelope:
    {
        "error": true,
        "message": "Human-readable error",
        "code": "ERROR_CODE",
        "detail": {...}   # optional extra info
    }
    """
    # Let DRF handle validation errors first
    response = exception_handler(exc, context)

    if response is not None:
        return Response({
            "error": True,
            "message": "Request validation failed.",
            "code": "VALIDATION_ERROR",
            "detail": response.data,
        }, status=response.status_code)

    # Handle our custom RoutingError
    if isinstance(exc, RoutingError):
        logger.warning(f"RoutingError: {exc}")
        return Response({
            "error": True,
            "message": str(exc),
            "code": "ROUTING_ERROR",
        }, status=status.HTTP_502_BAD_GATEWAY)

    # Handle all other unhandled exceptions
    logger.exception(f"Unhandled exception in view: {exc}")
    return Response({
        "error": True,
        "message": "An internal server error occurred.",
        "code": "INTERNAL_ERROR",
    }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
