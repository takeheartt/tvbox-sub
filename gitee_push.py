# -*- coding: utf-8 -*-
"""
把整理好的 tvbox.json 推到 Gitee。
第一次运行会自动建仓库（若不存在），之后每次覆盖更新。
令牌读取顺序：环境变量 GITEE_TOKEN -> %USERPROFILE%\.gitee_token.txt
"""
import base64
import json
import os
import sys
import time
import urllib.parse
import urllib.request

API = "https://gitee.com/api/v5"
REPO_NAME = "tvbox-sub"
HERE = os.path.dirname(os.path.abspath(__file__))
CONF = os.path.join(HERE, "gitee.conf.json")


def token():
    t = os.environ.get("GITEE_TOKEN", "").strip()
    if t:
        return t
    p = os.path.join(os.path.expanduser("~"), ".gitee_token.txt")
    if os.path.isfile(p):
        with open(p, encoding="utf-8") as f:
            return f.read().strip()
    sys.exit("找不到 Gitee 令牌：请把令牌写进 %USERPROFILE%\\.gitee_token.txt")


def req(method, path, params=None, body=None):
    url = API + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    data = None
    headers = {"User-Agent": "tvbox-builder"}
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json;charset=UTF-8"
    r = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "ignore")


def main():
    tk = token()
    st, me = req("GET", "/user", {"access_token": tk})
    if st != 200:
        sys.exit(f"令牌校验失败 {st}: {me}")
    owner = me["login"]
    print(f"已认证：{owner}")

    st, repos = req("GET", f"/users/{owner}/repos", {"access_token": tk, "per_page": 100})
    names = {r["name"] for r in repos} if isinstance(repos, list) else set()
    if REPO_NAME not in names:
        st, r = req("POST", "/user/repos", {"access_token": tk}, {
            "name": REPO_NAME,
            "description": "TVBox 订阅：自动合并去重、每日实测接口",
            "private": False,
            "auto_init": True,
            "has_issues": False,
            "has_wiki": False,
        })
        if st not in (200, 201):
            if "已存在" in str(r):
                print("仓库已存在，跳过创建")
            else:
                sys.exit(f"建仓库失败 {st}: {r}")
        else:
            print(f"已创建仓库 {owner}/{REPO_NAME}")
        time.sleep(2)

    branch = "master"
    st, info = req("GET", f"/repos/{owner}/{REPO_NAME}", {"access_token": tk})
    if st == 200:
        branch = info.get("default_branch") or "master"
        if info.get("private"):
            st2, _ = req("PATCH", f"/repos/{owner}/{REPO_NAME}", {"access_token": tk},
                         {"name": REPO_NAME, "private": False})
            print(f"仓库改为公开: {st2}")

    def put(path, content_bytes, msg):
        st, old = req("GET", f"/repos/{owner}/{REPO_NAME}/contents/{path}",
                      {"access_token": tk, "ref": branch})
        sha = old.get("sha") if isinstance(old, dict) and "sha" in old else None
        body = {
            "access_token": tk,
            "content": base64.b64encode(content_bytes).decode(),
            "message": msg,
            "branch": branch,
        }
        if sha:
            body["sha"] = sha
            st, res = req("PUT", f"/repos/{owner}/{REPO_NAME}/contents/{path}", None, body)
        else:
            st, res = req("POST", f"/repos/{owner}/{REPO_NAME}/contents/{path}", None, body)
        ok = st in (200, 201)
        print(f"{'更新' if sha else '新建'} {path}: {st} {'OK' if ok else res}")
        return ok

    with open(os.path.join(HERE, "tvbox.json"), "rb") as f:
        data = f.read()
    put("tvbox.json", data, f"自动更新 {time.strftime('%Y-%m-%d %H:%M')}")

    logp = os.path.join(HERE, "build.log")
    if os.path.isfile(logp) and os.path.getsize(logp) < 200_000:
        with open(logp, "rb") as f:
            put("build.log", f.read(), "构建日志")

    raw = f"https://gitee.com/{owner}/{REPO_NAME}/raw/{branch}/tvbox.json"
    with open(CONF, "w", encoding="utf-8") as f:
        json.dump({"owner": owner, "repo": REPO_NAME, "branch": branch, "raw": raw}, f, ensure_ascii=False, indent=1)
    print("订阅地址：" + raw)


if __name__ == "__main__":
    main()