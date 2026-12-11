"""F22 (compliance): the public review link goes to EVERY rater, never only to happy ones.

Showing the review link only to high raters ("review gating") is against Google's review policy
and the FTC's rule on consumer reviews. Checked at this tip: the code already returns the link for
every rating; only a model comment and a route docstring said otherwise. This is a guard, not a
failing-first test: it pins the policy so the link can never be gated later (the Phase 3 review
requests included).
"""
import pytest

LINK = "https://g.page/r/demo/review"


async def _job_link(client, tenant):
    oid = (await client.post("/api/orders", json={"complaint": "screen"}, headers=tenant)).json()["id"]
    return (await client.post(f"/api/orders/{oid}/public-link", headers=tenant)).json()["token"]


@pytest.mark.parametrize("system,rating", [
    ("five_point", 1),      # the 1-star rater
    ("five_point", 3),
    ("like", -1),           # thumbs down
    ("nps", 0),             # a detractor
    ("five_point", 5),
])
async def test_every_rater_gets_the_public_review_link(client, tenant, system, rating):
    r = await client.put("/api/feedback/settings", json={
        "system": system, "active": True, "google_review_url": LINK}, headers=tenant)
    assert r.status_code == 200, r.text
    tok = await _job_link(client, tenant)
    assert (await client.get(f"/api/public/track/{tok}")).json()["feedback"]["google_review_url"] == LINK
    sub = await client.post(f"/api/public/track/{tok}/feedback", json={"rating": rating, "comment": "meh"})
    assert sub.status_code == 200, sub.text
    assert sub.json()["google_review_url"] == LINK
