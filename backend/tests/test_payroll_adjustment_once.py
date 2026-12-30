"""Review follow-up to QA 12-18 M3: a repeated Idempotency-Key on POST /payroll/adjustment (a
double Enter, a retry after a timeout) writes one bonus, not two."""


async def _emp(client, h):
    import uuid
    r = await client.post("/api/staff/employees", json={
        "name": "Ivy", "email": f"ivy-{uuid.uuid4().hex[:6]}@test.dev", "password": "pw-emp-12345",
        "wage_type": "fixed", "wage_value": 0}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def test_repeated_key_adds_one_bonus(client, tenant):
    eid = await _emp(client, tenant)
    body = {"employee_id": eid, "kind": "bonus", "amount": 75, "note": "Great month", "month": "2026-06"}
    h = {**tenant, "Idempotency-Key": "adj-key-1"}
    a = await client.post("/api/payroll/adjustment", json=body, headers=h)
    b = await client.post("/api/payroll/adjustment", json=body, headers=h)
    assert a.status_code == 201 and b.status_code in (200, 201), (a.text, b.text)
    assert a.json()["id"] == b.json()["id"]
    row = next(i for i in (await client.get("/api/payroll/calculation?month=2026-06", headers=tenant)).json()["items"]
               if i["employee_id"] == eid)
    assert row["bonuses_total"] == 75

    # a new key is a new bonus
    c = await client.post("/api/payroll/adjustment", json=body, headers={**tenant, "Idempotency-Key": "adj-key-2"})
    assert c.status_code == 201 and c.json()["id"] != a.json()["id"]
