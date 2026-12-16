"""Open the phone page's live connection as the page does since review 2026-12-15
(15-web-admin 1): no key in the address; the key is the first message, and the server
answers {"type": "auth_ok"} before the state. ws_open() reads that answer, so a test's
first receive is the state, as it was when the key rode in the address."""
from __future__ import annotations

import json


async def ws_open(client, url, key, expect_ok=True, **kwargs):
    """client: an aiohttp TestClient or ClientSession; url: '/ws' or a full URL."""
    ws = await client.ws_connect(url, **kwargs)
    await ws.send_str(json.dumps({"type": "auth", "key": key}))
    if expect_ok:
        first = await ws.receive(timeout=5)
        data = json.loads(first.data) if isinstance(first.data, str) else None
        assert data == {"type": "auth_ok"}, (first.type, first.data)
    return ws
