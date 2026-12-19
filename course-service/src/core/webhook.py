"""Wire format shared by the grading event sender and receiver."""

import hmac


def sign_event(secret: str, timestamp: str, body: bytes) -> str:
    """Sign the timestamp and the exact bytes that will be sent."""
    message = timestamp.encode("ascii") + b"." + body
    digest = hmac.digest(secret.encode("utf-8"), message, "sha256")
    return f"sha256={digest.hex()}"
