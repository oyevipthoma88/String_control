"""Builders for real-format session strings used across the tests."""

from __future__ import annotations

import base64
import ipaddress
import struct

AUTH_KEY = bytes(range(256))
API_ID = 12345


def telethon_session(dc: int = 2, ip: str = "149.154.167.51", port: int = 443) -> str:
    packed = ipaddress.ip_address(ip).packed
    body = struct.pack(f">B{len(packed)}sH256s", dc, packed, port, AUTH_KEY)
    return "1" + base64.urlsafe_b64encode(body).decode()


def pyrogram_v2(dc: int = 2, api_id: int = API_ID, user_id: int = 777) -> str:
    body = struct.pack(">BI?256sQ?", dc, api_id, False, AUTH_KEY, user_id, False)
    return base64.urlsafe_b64encode(body).decode().rstrip("=")
