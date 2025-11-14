from __future__ import annotations

import pytest


@pytest.mark.asyncio
async def test_admin_page_contains_core_blocks(gateway_client):
    response = await gateway_client.get("/admin")
    assert response.status_code == 200
    html = response.text
    assert 'id="admin-app"' in html
    assert 'id="admin-token-form"' in html
    assert 'id="admin-user-form"' in html
    assert 'id="admin-audit-list"' in html
    assert 'admin-console.js' in html
