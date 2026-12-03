"""Domain errors rendered as ``{"detail": CODE, "message": ...}``."""

from __future__ import annotations


class ApiError(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def malformed(detail: str = "bbox must be min_lng,min_lat,max_lng,max_lat") -> ApiError:
    return ApiError(422, "BBOX_MALFORMED", detail)


def too_large(limit: str = "2 degrees") -> ApiError:
    return ApiError(422, "BBOX_TOO_LARGE", f"bbox span must not exceed {limit} on either axis")


def out_of_range(detail: str) -> ApiError:
    return ApiError(422, "BBOX_OUT_OF_RANGE", detail)


def cursor_invalid(detail: str = "cursor is malformed") -> ApiError:
    return ApiError(422, "CURSOR_INVALID", detail)


def cursor_mismatch() -> ApiError:
    return ApiError(
        422, "CURSOR_MISMATCH", "cursor does not belong to this street/filter combination"
    )


def street_not_found(code: str) -> ApiError:
    return ApiError(404, "STREET_NOT_FOUND", f"street {code!r} does not exist")


def validation(detail: str = "request parameters are invalid") -> ApiError:
    return ApiError(422, "VALIDATION_ERROR", detail)
