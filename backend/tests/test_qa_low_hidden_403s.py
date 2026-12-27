"""QA low #10: limited roles got 403s nobody saw on screens they may open: the morning brief (only
for the people the owner chose) now answers "off" quietly. The currency list stays with "View
finance"; the screens don't ask for it without that right."""
import pytest

from backend.tests.test_sense_sprint1 import _register, _staff


@pytest.mark.asyncio
async def test_brief_for_someone_not_chosen_is_off_not_refused(client):
    H, _ = await _register(client)
    T = await _staff(client, H, {"can_view_finance": False, "can_create_tickets": True})
    r = await client.get("/api/sense/brief", headers=T)
    assert r.status_code == 200, r.text
    assert r.json() == {"enabled": False}


