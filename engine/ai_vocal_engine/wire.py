"""Shared UTF-8 NDJSON budgets, including the terminating newline."""
import json
import logging

MAX_LINE = 65536
VERSION = 2


def encode_request(message: dict) -> bytes:
    raw = (json.dumps(message, ensure_ascii=True, allow_nan=False) + "\n").encode("utf-8")
    if len(raw) > MAX_LINE:
        raise ValueError("Request exceeds the 65536 byte protocol limit.")
    return raw


def error_payload(code, message):
    return {"code": str(code)[:80], "message": str(message)[:2000]}


def encode_response(message: dict) -> str:
    try:
        return encode_request(message).decode("utf-8")
    except (ValueError, TypeError, OverflowError, RecursionError):
        # Never truncate serialized bytes/JSON or report a truncated result as success.
        logging.warning("Protocol response could not fit the serialization budget")
        fallback = {key: value for key, value in message.items() if key in ("id", "protocol_version")}
        original = message.get("payload", {}).get("error")
        if isinstance(original, dict) and original.get("code"):
            payload = {**error_payload(original["code"], original.get("message", "Operation failed.")), "details_truncated": True}
        else:
            payload = error_payload("MESSAGE_TOO_LARGE", "Response exceeds the protocol budget or contains non-JSON values. Request fewer details; see local diagnostics.")
        fallback.update(type="error", payload=payload)
        return encode_request(fallback).decode("utf-8")
