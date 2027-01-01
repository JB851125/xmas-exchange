"""注音交換禮物 API — one Lambda behind an HTTP API.

Game: everyone writes a zhuyin "riddle" (e.g. ㄇㄎㄅ = 馬克杯) plus an optional hint
and a secret answer. After the host draws, each person anonymously gets someone
else's riddle, guesses what gift it means, and buys it. The host reveals who wrote
what (and the answers) on the day.

Table layout (single DynamoDB table, partition key `pk`):
  META          -> {drawn, revealed, budget, date, pool?}
  P#<id>        -> {id, nick, zy, hint, answer, tokenHash, joinedAt, drew?, guess?, opened?}

Party day ("gift pool"): every gift is known only by its riddle. META.pool keeps
  {left: [writer ids], done: [writer ids], cur: writer id | None, open: bool, redraws: int}
The host draws from `left`; whoever is drawing can ask for a redraw (own riddle /
own purchase). Names, the buyer's guess and the answer appear only once `open`.

Participants have no account. On joining they get a random personal code
(token); only its SHA-256 hash is stored. The host uses ADMIN_KEY.
"""
import base64
import hashlib
import json
import os
import random
import secrets
import time
import uuid

import boto3
from boto3.dynamodb.conditions import Attr

TABLE = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])
ADMIN_KEY = os.environ.get("ADMIN_KEY", "")
MIN_PEOPLE = 3
MAX_PEOPLE = 100
LIMITS = {"nick": 20, "hint": 100, "answer": 30, "guess": 30, "budget": 30, "date": 30}
ZY_MAX = 8
ZHUYIN = set("ㄅㄆㄇㄈㄉㄊㄋㄌㄍㄎㄏㄐㄑㄒㄓㄔㄕㄖㄗㄘㄙㄧㄨㄩㄚㄛㄜㄝㄞㄟㄠㄡㄢㄣㄤㄥㄦ")
TONES = set("ˊˇˋ˙")


# ---------- helpers ----------
def resp(code, body):
    return {
        "statusCode": code,
        "headers": {"content-type": "application/json; charset=utf-8"},
        "body": json.dumps(body, ensure_ascii=False, default=str),
    }


def err(code, msg):
    return resp(code, {"error": msg})


def sha(s):
    return hashlib.sha256(s.encode()).hexdigest()


def clean(body, field, required=False):
    v = str(body.get(field) or "").strip()[: LIMITS[field]]
    if required and not v:
        raise ValueError({"nick": "暱稱"}.get(field, field))
    return v


def clean_zy(body):
    raw = "".join(str(body.get("zy") or "").split())
    if not raw or any(c not in ZHUYIN and c not in TONES for c in raw):
        raise ValueError("注音（只能用注音符號）")
    if sum(c in ZHUYIN for c in raw) > ZY_MAX:
        raise ValueError(f"注音（最多 {ZY_MAX} 個）")
    if raw[0] in TONES:
        raise ValueError("注音（不能用聲調開頭）")
    return raw


def entry_from(body):
    return {
        "nick": clean(body, "nick", True),
        "zy": clean_zy(body),
        "hint": clean(body, "hint"),
        "answer": clean(body, "answer"),
    }


def get_meta():
    base = {"pk": "META", "drawn": False, "revealed": False, "budget": "", "date": ""}
    return {**base, **(TABLE.get_item(Key={"pk": "META"}).get("Item") or {})}


def put_meta(meta):
    TABLE.put_item(Item=meta)


def people():
    items, kw = [], {"FilterExpression": Attr("pk").begins_with("P#")}
    while True:
        r = TABLE.scan(**kw)
        items += r["Items"]
        if "LastEvaluatedKey" not in r:
            break
        kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]
    return sorted(items, key=lambda p: (p["joinedAt"], p["id"]))


def find_by_token(token):
    if not token or not isinstance(token, str):
        return None
    th = sha(token)
    return next((p for p in people() if secrets.compare_digest(p["tokenHash"], th)), None)


def is_admin(body):
    key = str(body.get("key") or "")
    return bool(ADMIN_KEY) and secrets.compare_digest(key.encode(), ADMIN_KEY.encode())


# ---------- routes ----------
def state(_body):
    meta, ps = get_meta(), people()
    out = {
        "budget": meta.get("budget", ""),
        "date": meta.get("date", ""),
        "drawn": bool(meta.get("drawn")),
        "revealed": bool(meta.get("revealed")),
        "minPeople": MIN_PEOPLE,
        # names only: nobody can see which riddle belongs to whom
        "participants": [{"id": p["id"], "nick": p["nick"], "joinedAt": p["joinedAt"]} for p in ps],
    }
    if out["drawn"] and meta.get("pool"):
        out["pool"] = pool_view(meta["pool"], ps)
    if out["drawn"] and out["revealed"]:
        out["reveal"] = [
            {"zy": w["zy"], "hint": w.get("hint", ""), "answer": w.get("answer", ""), "writer": w["nick"],
             "drawer": next((d["nick"] for d in ps if d.get("drew") == w["id"]), "?")}
            for w in ps if any(d.get("drew") == w["id"] for d in ps)
        ]
    return resp(200, out)


def join(body):
    if get_meta().get("drawn"):
        return err(409, "已經抽完籤，報名已關閉")
    if len(people()) >= MAX_PEOPLE:
        return err(409, "人數已滿")
    try:
        item = entry_from(body)
    except ValueError as e:
        return err(400, f"請檢查 {e.args[0]}")
    token = secrets.token_urlsafe(9)
    pid = uuid.uuid4().hex[:12]
    item.update(pk=f"P#{pid}", id=pid, tokenHash=sha(token), joinedAt=int(time.time() * 1000))
    TABLE.put_item(Item=item, ConditionExpression="attribute_not_exists(pk)")
    return resp(201, {"token": token, "id": pid})


def me(body):
    p = find_by_token(body.get("token"))
    if not p:
        return err(404, "找不到這組代碼")
    out = {k: p.get(k, "") for k in ("id", "nick", "zy", "hint", "answer", "guess")}
    out["opened"] = bool(p.get("opened"))
    if p.get("drew"):
        w = TABLE.get_item(Key={"pk": f"P#{p['drew']}"}).get("Item") or {}
        # anonymous: the writer's name and answer stay hidden until the host reveals
        out["drew"] = {"zy": w.get("zy", "?"), "hint": w.get("hint", "")}
    return resp(200, out)


def update_me(body):
    p = find_by_token(body.get("token"))
    if not p:
        return err(404, "找不到這組代碼")
    if get_meta().get("drawn"):
        return err(409, "已經抽完籤，不能再修改")
    try:
        p.update(entry_from(body))
    except ValueError as e:
        return err(400, f"請檢查 {e.args[0]}")
    TABLE.put_item(Item=p)
    return resp(200, {"ok": True})


def leave(body):
    p = find_by_token(body.get("token"))
    if not p:
        return err(404, "找不到這組代碼")
    if get_meta().get("drawn"):
        return err(409, "已經抽完籤，請找主辦人處理")
    TABLE.delete_item(Key={"pk": p["pk"]})
    return resp(200, {"ok": True})


def save_guess(body):
    p = find_by_token(body.get("token"))
    if not p:
        return err(404, "找不到這組代碼")
    if not p.get("drew"):
        return err(409, "還沒抽籤")
    p["guess"] = clean(body, "guess")
    TABLE.put_item(Item=p)
    return resp(200, {"ok": True})


def mark_opened(body):
    p = find_by_token(body.get("token"))
    if not p:
        return err(404, "找不到這組代碼")
    if not p.get("drew"):
        return err(409, "還沒抽籤")
    if not p.get("opened"):
        p["opened"] = True
        TABLE.put_item(Item=p)
    return resp(200, {"ok": True})


def admin_progress(_body):
    """Who has unwrapped their riddle and who has written a guess. Never what they drew or guessed."""
    return resp(200, {"people": [
        {"id": p["id"], "nick": p["nick"], "opened": bool(p.get("opened")), "guessed": bool(p.get("guess"))}
        for p in people()
    ]})


def admin_reissue(body):
    """Give a participant who lost their code a new one. The old code stops working."""
    p = TABLE.get_item(Key={"pk": f"P#{str(body.get('id') or '')}"}).get("Item")
    if not p:
        return err(404, "找不到這位參加者")
    token = secrets.token_urlsafe(9)
    p["tokenHash"] = sha(token)
    TABLE.put_item(Item=p)
    return resp(200, {"token": token, "nick": p["nick"]})


# ---------- party day: gift pool ----------
def gift_info(writer, ps, opened):
    """What the room may see about one gift. Names and answers only once opened."""
    g = {"id": writer["id"], "zy": writer["zy"], "hint": writer.get("hint", "")}
    if opened:
        buyer = next((d for d in ps if d.get("drew") == writer["id"]), {})
        g.update(writer=writer["nick"], answer=writer.get("answer", ""),
                 buyer=buyer.get("nick", "?"), guess=buyer.get("guess", ""))
    return g


def pool_view(pool, ps):
    by_id = {p["id"]: p for p in ps}
    cur = by_id.get(pool.get("cur"))
    return {
        "left": [by_id[i]["zy"] for i in pool["left"] if i in by_id],
        "leftCount": len(pool["left"]),
        "done": [gift_info(by_id[i], ps, True) for i in pool["done"] if i in by_id],
        "cur": gift_info(cur, ps, bool(pool.get("open"))) if cur else None,
        "open": bool(pool.get("open")),
        "redraws": int(pool.get("redraws", 0)),
        "total": len(pool["left"]) + len(pool["done"]),
    }


def _pool_meta():
    meta = get_meta()
    if not meta.get("drawn"):
        return meta, None, err(409, "還沒抽籤")
    pool = meta.get("pool")
    if not pool:
        ps = people()
        drawn_ids = {d.get("drew") for d in ps}
        writers = [p["id"] for p in ps if p["id"] in drawn_ids]
        pool = {"left": writers, "done": [], "cur": None, "open": False, "redraws": 0}
    return meta, pool, None


def _save_pool(meta, pool):
    meta["pool"] = pool
    put_meta(meta)
    return resp(200, {"ok": True})


def pool_draw(_body):
    meta, pool, e = _pool_meta()
    if e:
        return e
    if pool.get("cur"):
        return err(409, "這一份還沒開完")
    if not pool["left"]:
        return err(409, "禮物都抽完了")
    pool.update(cur=random.SystemRandom().choice(pool["left"]), open=False)
    return _save_pool(meta, pool)


def pool_redraw(_body):
    meta, pool, e = _pool_meta()
    if e:
        return e
    if not pool.get("cur") or pool.get("open"):
        return err(409, "現在不能重抽")
    others = [i for i in pool["left"] if i != pool["cur"]]
    if not others:
        return err(409, "只剩這一份了，可以跟上一位交換")
    pool.update(cur=random.SystemRandom().choice(others), redraws=int(pool.get("redraws", 0)) + 1)
    return _save_pool(meta, pool)


def pool_open(_body):
    meta, pool, e = _pool_meta()
    if e:
        return e
    if not pool.get("cur"):
        return err(409, "還沒抽禮物")
    pool["open"] = True
    return _save_pool(meta, pool)


def pool_next(_body):
    meta, pool, e = _pool_meta()
    if e:
        return e
    if not pool.get("cur") or not pool.get("open"):
        return err(409, "先揭曉這一份")
    pool["left"].remove(pool["cur"])
    pool["done"].append(pool["cur"])
    pool.update(cur=None, open=False)
    return _save_pool(meta, pool)


def pool_reset(_body):
    meta = get_meta()
    meta.pop("pool", None)
    put_meta(meta)
    return resp(200, {"ok": True})


def admin_wipe(body):
    """Delete everything (all riddles, draw results, pool, budget/date) to start over."""
    if body.get("confirm") != "清空":
        return err(400, "請輸入「清空」確認")
    for p in people():
        TABLE.delete_item(Key={"pk": p["pk"]})
    TABLE.delete_item(Key={"pk": "META"})
    return resp(200, {"ok": True})


def admin_check(_body):
    return resp(200, {"ok": True})


def admin_config(body):
    meta = get_meta()
    meta.update(budget=clean(body, "budget"), date=clean(body, "date"))
    put_meta(meta)
    return resp(200, {"ok": True})


def admin_draw(_body):
    meta = get_meta()
    if meta.get("drawn"):
        return err(409, "已經抽過了，要重抽請先重設")
    ps = people()
    if len(ps) < MIN_PEOPLE:
        return err(409, f"至少要 {MIN_PEOPLE} 人")
    ids = [p["id"] for p in ps]
    random.SystemRandom().shuffle(ids)
    # Each person draws the riddle of the next person in the shuffled loop:
    # nobody draws their own, and no two people simply swap.
    drew = {ids[i]: ids[(i + 1) % len(ids)] for i in range(len(ids))}
    for p in ps:
        p["drew"] = drew[p["id"]]
        TABLE.put_item(Item=p)
    meta.update(drawn=True, revealed=False, drawnAt=int(time.time() * 1000))
    put_meta(meta)
    return resp(200, {"ok": True, "count": len(ids)})


def admin_reset(_body):
    for p in people():
        if "drew" in p or "guess" in p or "opened" in p:
            p.pop("drew", None)
            p.pop("guess", None)
            p.pop("opened", None)
            TABLE.put_item(Item=p)
    meta = get_meta()
    meta.update(drawn=False, revealed=False)
    meta.pop("drawnAt", None)
    meta.pop("pool", None)
    put_meta(meta)
    return resp(200, {"ok": True})


def admin_reveal(body):
    meta = get_meta()
    if not meta.get("drawn"):
        return err(409, "還沒抽籤")
    meta["revealed"] = bool(body.get("revealed"))
    put_meta(meta)
    return resp(200, {"ok": True})


def admin_remove(body):
    if get_meta().get("drawn"):
        return err(409, "抽籤後不能移除，請先重設")
    TABLE.delete_item(Key={"pk": f"P#{str(body.get('id') or '')}"})
    return resp(200, {"ok": True})


ROUTES = {
    ("GET", "/state"): state,
    ("POST", "/join"): join,
    ("POST", "/me"): me,
    ("POST", "/me/update"): update_me,
    ("POST", "/me/leave"): leave,
    ("POST", "/me/guess"): save_guess,
    ("POST", "/me/opened"): mark_opened,
}
ADMIN_ROUTES = {
    "/admin/check": admin_check,
    "/admin/config": admin_config,
    "/admin/draw": admin_draw,
    "/admin/reset": admin_reset,
    "/admin/reveal": admin_reveal,
    "/admin/remove": admin_remove,
    "/admin/pool/draw": pool_draw,
    "/admin/pool/redraw": pool_redraw,
    "/admin/pool/open": pool_open,
    "/admin/pool/next": pool_next,
    "/admin/pool/reset": pool_reset,
    "/admin/wipe": admin_wipe,
    "/admin/progress": admin_progress,
    "/admin/reissue": admin_reissue,
}


def handler(event, _context):
    method = event.get("requestContext", {}).get("http", {}).get("method", "GET")
    path = event.get("rawPath", "/")
    if method == "OPTIONS":
        return {"statusCode": 204}
    raw = event.get("body") or "{}"
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode()
    try:
        body = json.loads(raw)
        if not isinstance(body, dict):
            raise ValueError
    except ValueError:
        return err(400, "格式錯誤")

    if (method, path) in ROUTES:
        return ROUTES[(method, path)](body)
    if method == "POST" and path in ADMIN_ROUTES:
        if not is_admin(body):
            return err(403, "主辦人密碼錯誤")
        return ADMIN_ROUTES[path](body)
    return err(404, "not found")
