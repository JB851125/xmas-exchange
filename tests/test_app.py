"""Local test with moto (no real AWS). Run: python3 tests/test_app.py"""
import json
import os
import sys

os.environ.update(AWS_DEFAULT_REGION="ap-northeast-1", AWS_ACCESS_KEY_ID="x", AWS_SECRET_ACCESS_KEY="x",
                  TABLE_NAME="xmas", ADMIN_KEY="host-password")
from moto import mock_aws  # noqa: E402

with mock_aws():
    import boto3
    boto3.client("dynamodb").create_table(
        TableName="xmas", BillingMode="PAY_PER_REQUEST",
        AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}],
        KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}])
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
    import app

    def call(method, path, body=None):
        r = app.handler({"rawPath": path, "requestContext": {"http": {"method": method}},
                         "body": json.dumps(body) if body is not None else None}, None)
        return r["statusCode"], json.loads(r["body"])

    assert call("GET", "/state")[1]["participants"] == []
    assert call("POST", "/join", {"nick": "x", "zy": "abc"})[0] == 400          # not zhuyin
    assert call("POST", "/join", {"nick": "x", "zy": "ˇㄇ"})[0] == 400          # tone first
    assert call("POST", "/join", {"nick": "x", "zy": "ㄅ" * 9})[0] == 400        # too long
    assert call("POST", "/join", {"nick": "", "zy": "ㄇ"})[0] == 400

    riddles = {"Max": ("ㄇㄎㄅ", "馬克杯"), "K": ("ㄋㄋㄅ", "暖暖包"), "小麋鹿": ("ㄒㄈ", "香氛"),
               "Kevin": ("ㄎㄈㄉ", "咖啡豆"), "Amy": ("ㄕ", "書")}
    tokens = {}
    for n, (zy, ans) in riddles.items():
        code, r = call("POST", "/join", {"nick": n, "zy": zy, "hint": "冬天用得到", "answer": ans})
        assert code == 201, r
        tokens[n] = r["token"]
    st = call("GET", "/state")[1]
    dumped = json.dumps(st, ensure_ascii=False)
    assert len(st["participants"]) == 5 and "ㄇㄎㄅ" not in dumped and "馬克杯" not in dumped

    assert call("POST", "/me/update", {"token": tokens["Amy"], "nick": "Amy", "zy": "ㄕˉ"})[0] == 400
    assert call("POST", "/me/update", {"token": tokens["Amy"], "nick": "Amy", "zy": "ㄕˊ"})[0] == 200
    assert call("POST", "/me/leave", {"token": tokens.pop("Amy")})[0] == 200
    riddles.pop("Amy")
    assert call("POST", "/me", {"token": "bogus"})[0] == 404

    assert call("POST", "/admin/draw", {"key": "wrong"})[0] == 403
    assert call("POST", "/admin/config", {"key": "host-password", "budget": "NT$500", "date": "12/24"})[0] == 200
    assert call("POST", "/admin/draw", {"key": "host-password"})[0] == 200
    assert call("POST", "/admin/draw", {"key": "host-password"})[0] == 409
    assert call("POST", "/join", {"nick": "late", "zy": "ㄅ"})[0] == 409

    got = {}
    for n, t in tokens.items():
        me = call("POST", "/me", {"token": t})[1]
        d = me["drew"]
        assert set(d) == {"zy", "hint"}, "writer name and answer must stay hidden"
        assert d["zy"] != riddles[n][0], "drew own riddle"
        got[n] = d["zy"]
    assert sorted(got.values()) == sorted(z for z, _ in riddles.values()), "each riddle drawn exactly once"

    st = call("GET", "/state")[1]
    assert st["drawn"] and "reveal" not in st and st["budget"] == "NT$500"
    call("POST", "/admin/reveal", {"key": "host-password", "revealed": True})
    rv = call("GET", "/state")[1]["reveal"]
    assert len(rv) == 4 and all(r["drawer"] != r["writer"] for r in rv)
    assert {r["zy"]: r["answer"] for r in rv}["ㄇㄎㄅ"] == "馬克杯"
    call("POST", "/admin/reveal", {"key": "host-password", "revealed": False})

    # ---- progress (host sees who opened / guessed, never content) ----
    pr = call("POST", "/admin/progress", {"key": "host-password"})[1]["people"]
    assert all(not x["opened"] and not x["guessed"] for x in pr)
    assert call("POST", "/me/opened", {"token": tokens["Max"]})[0] == 200
    assert call("POST", "/me", {"token": tokens["Max"]})[1]["opened"] is True
    assert call("POST", "/admin/progress", {"key": "wrong"})[0] == 403

    # ---- reissue a lost code ----
    kid = next(x["id"] for x in pr if x["nick"] == "K")
    code, r = call("POST", "/admin/reissue", {"key": "host-password", "id": kid})
    assert code == 200 and r["nick"] == "K"
    assert call("POST", "/me", {"token": tokens["K"]})[0] == 404, "old code must stop working"
    tokens["K"] = r["token"]
    assert "drew" in call("POST", "/me", {"token": tokens["K"]})[1]
    assert call("POST", "/admin/reissue", {"key": "wrong", "id": kid})[0] == 403

    # ---- guesses ----
    assert call("POST", "/me/guess", {"token": tokens["Max"], "guess": "猜猜看"})[0] == 200
    assert call("POST", "/me", {"token": tokens["Max"]})[1]["guess"] == "猜猜看"
    pr = {x["nick"]: x for x in call("POST", "/admin/progress", {"key": "host-password"})[1]["people"]}
    assert {k: pr["Max"][k] for k in ("opened", "guessed")} == {"opened": True, "guessed": True} and not pr["K"]["opened"]
    assert "ㄇ" not in json.dumps(pr, ensure_ascii=False) and "猜猜看" not in json.dumps(pr, ensure_ascii=False)

    # ---- party day: gift pool ----
    K = {"key": "host-password"}
    assert call("POST", "/admin/pool/open", K)[0] == 409           # nothing drawn yet
    assert call("POST", "/admin/pool/draw", K)[0] == 200
    pool = call("GET", "/state")[1]["pool"]
    assert pool["leftCount"] == 4 and pool["cur"] and set(pool["cur"]) == {"id", "zy", "hint"}, "no names before open"
    first = pool["cur"]["zy"]
    assert call("POST", "/admin/pool/next", K)[0] == 409           # must open first
    assert call("POST", "/admin/pool/redraw", K)[0] == 200
    pool = call("GET", "/state")[1]["pool"]
    assert pool["cur"]["zy"] != first and pool["redraws"] == 1
    assert call("POST", "/admin/pool/open", K)[0] == 200
    cur = call("GET", "/state")[1]["pool"]["cur"]
    assert {"writer", "buyer", "answer", "guess"} <= set(cur)
    assert cur["writer"] != cur["buyer"]
    assert call("POST", "/admin/pool/redraw", K)[0] == 409         # no redraw after open
    seen = {cur["zy"]}
    assert call("POST", "/admin/pool/next", K)[0] == 200
    for _ in range(3):
        assert call("POST", "/admin/pool/draw", K)[0] == 200
        st = call("GET", "/state")[1]["pool"]
        if st["leftCount"] == 1:
            assert call("POST", "/admin/pool/redraw", K)[0] == 409  # last one: nothing to swap with
        seen.add(st["cur"]["zy"])
        call("POST", "/admin/pool/open", K)
        call("POST", "/admin/pool/next", K)
    pool = call("GET", "/state")[1]["pool"]
    assert pool["leftCount"] == 0 and len(pool["done"]) == 4 and len(seen) == 4
    assert call("POST", "/admin/pool/draw", K)[0] == 409
    assert call("POST", "/admin/pool/reset", K)[0] == 200
    assert "pool" not in call("GET", "/state")[1]

    assert call("POST", "/admin/reset", {"key": "host-password"})[0] == 200
    k = call("POST", "/me", {"token": tokens["Max"]})[1]
    assert "drew" not in k and not k["guess"] and not k["opened"]

    # ---- wipe everything ----
    assert call("POST", "/admin/wipe", {"key": "host-password"})[0] == 400          # needs confirm word
    assert call("POST", "/admin/wipe", {"key": "wrong", "confirm": "清空"})[0] == 403
    assert call("POST", "/admin/wipe", {"key": "host-password", "confirm": "清空"})[0] == 200
    st = call("GET", "/state")[1]
    assert st["participants"] == [] and not st["drawn"] and st["budget"] == ""
    assert call("POST", "/me", {"token": tokens["Max"]})[0] == 404
    print("all tests passed ✅", got)
