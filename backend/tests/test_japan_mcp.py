import json

from app.security import mint_token
from tests.conftest import admin_token, auth, employee_token

MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def hr_token(tenant_id="toyota-demo"):
    return mint_token(sub="corporate:toyota-hr", role="corporate_admin", scopes=["plan:read"], tenant_id=tenant_id)


def patch_service(client, service, enabled):
    return client.patch(f"/api/v1/admin/tenants/toyota-demo/service-access/{service}",
                        headers=auth(admin_token()), json={"enabled": enabled, "reason": "Test change"})


def mcp_call(client, method, params=None, token=None):
    headers = dict(MCP_HEADERS)
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    response = client.post("/mcp", headers=headers, content=json.dumps(body))
    assert response.status_code == 200, response.text
    return response.json()


def test_nisa_quota_and_account_id(demo):
    client, _ = demo
    quota = client.get("/api/v2/client/me/nisa/quota", headers=auth(employee_token()))
    assert quota.status_code == 200
    body = quota.json()
    assert body["nisa_account_id"].startswith("NISA-TYO-")
    assert body["tsumitate"]["annual_limit_jpy"] == 1_200_000
    assert body["tsumitate"]["used_ytd_jpy"] == 11 * 31_000
    assert body["lifetime"]["used_jpy"] <= 18_000_000
    holdings = client.get("/api/v2/client/me/nisa/holdings", headers=auth(employee_token())).json()
    assert holdings["holdings"] and holdings["market_value_jpy"] > 0


def test_zaikei_eligibility_and_dc_profile(demo):
    client, _ = demo
    assert client.get("/api/v2/client/me/zaikei/summary", headers=auth(employee_token())).status_code == 200
    denied = client.get("/api/v2/client/me/zaikei/summary", headers=auth(employee_token("EMP-003")))
    assert denied.status_code == 403 and denied.json()["error"]["code"] == "INSUFFICIENT_PERMISSIONS"
    dc = client.get("/api/v2/client/me/pension/dc-profile", headers=auth(employee_token())).json()
    assert dc["plan_type_label"].startswith("Corporate DC") and dc["ideco_plus"]["employer_eligible"] is False


def test_nisa_service_switch_blocks_calls(demo):
    client, _ = demo
    assert patch_service(client, "nisa", False).status_code == 200
    denied = client.get("/api/v2/client/me/nisa/account", headers=auth(employee_token()))
    assert denied.json()["error"]["code"] == "SERVICE_ACCESS_DISABLED"
    assert client.get("/api/v2/client/me/zaikei/summary", headers=auth(employee_token())).status_code == 200
    hr = client.get("/api/v2/corporate/tenants/toyota-demo/plans/nisa", headers=auth(hr_token()))
    assert hr.status_code == 403 and hr.json()["error"]["code"] == "SERVICE_ACCESS_DISABLED"
    assert patch_service(client, "nisa", True).status_code == 200


def test_hr_reports_are_aggregate_only(demo):
    client, _ = demo
    assert client.get("/api/v2/corporate/tenants/toyota-demo/plans/stock",
                      headers=auth(employee_token())).status_code == 403
    assert client.get("/api/v2/corporate/tenants/secondary-demo/plans/stock",
                      headers=auth(hr_token())).status_code == 403
    for plan in ("overview", "stock", "equity", "pension", "nisa", "zaikei", "wellness"):
        response = client.get(f"/api/v2/corporate/tenants/toyota-demo/plans/{plan}", headers=auth(hr_token()))
        assert response.status_code == 200, plan
        text = response.text
        assert "EMP-001" not in text and "Aiko" not in text and "NISA-TYO" not in text
        assert "privacy_rule" in response.json()


def test_mcp_lists_tools_and_enforces_policy(demo):
    client, _ = demo
    tools = mcp_call(client, "tools/list")["result"]["tools"]
    names = {t["name"] for t in tools}
    assert {"nisa_get_quota", "stock_get_summary", "hr_equity_plan_stats", "zaikei_get_summary"} <= names
    assert not any("admin" in n for n in names)
    nisa = next(t for t in tools if t["name"] == "nisa_get_quota")
    assert nisa["_meta"]["service"] == "nisa" and nisa["annotations"]["readOnlyHint"] is True

    token = employee_token()
    result = mcp_call(client, "tools/call", {"name": "nisa_get_quota", "arguments": {}}, token)["result"]
    payload = json.loads(result["content"][0]["text"])
    assert payload["tsumitate"]["annual_limit_jpy"] == 1_200_000

    patch_service(client, "nisa", False)
    result = mcp_call(client, "tools/call", {"name": "nisa_get_quota", "arguments": {"auth_token": f"Bearer {token}"}})["result"]
    assert json.loads(result["content"][0]["text"])["error"]["code"] == "SERVICE_ACCESS_DISABLED"
    patch_service(client, "nisa", True)

    hr = mcp_call(client, "tools/call", {"name": "hr_equity_plan_stats", "arguments": {}}, hr_token())["result"]
    assert "awards_by_type" in json.loads(hr["content"][0]["text"])
    denied = mcp_call(client, "tools/call", {"name": "hr_nisa_stats", "arguments": {}}, token)["result"]
    assert json.loads(denied["content"][0]["text"])["error"]["code"] == "INSUFFICIENT_PERMISSIONS"
