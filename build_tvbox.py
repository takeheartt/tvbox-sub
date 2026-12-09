# -*- coding: utf-8 -*-
"""
TVBox 订阅整理：拉取两个源 -> 合并 -> 剔除网盘/登录/工具类 -> 实测接口 -> 输出标准配置
- 源1(CMS json 接口)：真实请求 ac=videolist&wd=xx，验证有播放地址且能打开
- 源2(嗷呜 spider 站点)：校验远程 spider jar 可下载且 md5 一致，站点保留
"""
import hashlib, json, os, re, ssl, sys, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor

SRC1 = "https://pz.v88.qzz.io?format=1&source=jin18"
SRC2 = "https://9763.kstore.vip/aowu.json"
UA = "okhttp/3.12.0"
HERE = os.path.dirname(os.path.abspath(__file__))

# 网盘 / 需要登录 / 非影视工具类，一律剔除
BLACKLIST = [
    "盘搜", "网盘", "夸克", "阿里云", "天翼", "115", "百度云盘", "迅雷",
    "推送", "壁纸",
]
# 明确是网盘业务的 spider（配置中心/资源中心/应用商店/更新日期保留）
PAN_API = ["csp_PanHjAmns", "csp_PSfishAmns", "csp_PSdjuAmns", "csp_PushAmns",
           "csp_WPbzmAmns"]

ctx = ssl.create_default_context()
ctx.check_hostname = False
ctx.verify_mode = ssl.CERT_NONE


def get(url, timeout=20, headers=None, limit=None):
    h = {"User-Agent": UA, "Accept": "*/*"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
        return r.status, r.read() if limit is None else r.read(limit)


CACHE = os.path.join(HERE, "cache")


def fetch_json(url, cache_name, attempts=3):
    """带重试 + 本地缓存兜底：源站偶发 5xx/超时时不会把整份订阅清零"""
    os.makedirs(CACHE, exist_ok=True)
    cp = os.path.join(CACHE, cache_name)
    for i in range(attempts):
        try:
            _, body = get(url, timeout=25)
            txt = body.decode("utf-8", "ignore")
            data = json.loads(txt)
            with open(cp, "w", encoding="utf-8") as f:
                f.write(txt)
            return data
        except Exception as e:
            print(f"[warn] {cache_name} 第{i+1}次拉取失败: {type(e).__name__}", file=sys.stderr)
            if i + 1 < attempts:
                time.sleep(3 + 3 * i)
    if os.path.isfile(cp):
        print(f"[warn] {cache_name} 使用本地缓存兜底", file=sys.stderr)
        with open(cp, encoding="utf-8") as f:
            return json.load(f)
    raise RuntimeError(f"{cache_name} 三次拉取均失败且无缓存")


def banned(name, api):
    if api in PAN_API:
        return True
    text = f"{name} {api}"
    return any(kw in text for kw in BLACKLIST)


def load_sources():
    items = []

    # 源1：CMS 接口
    try:
        j = fetch_json(SRC1, "src1.json")
        for _, v in (j.get("api_site") or {}).items():
            api = v.get("api", "")
            m = re.search(r"[?&]url=(.+)$", api)
            if m:
                api = urllib.parse.unquote(m.group(1))
            items.append({"name": v.get("name", ""), "api": api, "type": 1, "origin": "jin18"})
    except Exception as e:
        print(f"[warn] 源1 拉取失败: {e}", file=sys.stderr)

    # 源2：spider 站点 + 公共部分
    tail = {"lives": [], "parses": [], "doh": [], "rules": [], "spider": ""}
    try:
        j = fetch_json(SRC2, "src2.json")
        tail["spider"] = j.get("spider", "")
        for s in j.get("sites", []):
            if s.get("type") != 3:
                continue
            items.append({
                "name": s.get("name", ""), "api": s.get("api", ""), "type": 3,
                "key": s.get("key", ""), "ext": s.get("ext", ""),
                "searchable": s.get("searchable", 1), "quickSearch": s.get("quickSearch", 1),
                "changeable": s.get("changeable", 1), "style": s.get("style"),
                "genre": s.get("genre"), "origin": "aowu",
            })
        for lv in j.get("lives", []):
            if lv.get("type") == 0 and str(lv.get("url", "")).startswith("http"):
                tail["lives"].append(lv)
        for p in j.get("parses", []):
            if p.get("type") == 0 and str(p.get("url", "")).startswith("http"):
                tail["parses"].append(p)
        tail["doh"] = j.get("doh", [])
        tail["rules"] = j.get("rules", [])
    except Exception as e:
        print(f"[warn] 源2 拉取失败: {e}", file=sys.stderr)

    seen, out = set(), []
    for it in items:
        key = f"{it['type']}|{it['api']}|{it.get('ext') or ''}"
        if key in seen:
            continue
        seen.add(key)
        out.append(it)
    return out, tail


def check_spider(spider):
    """spider 形如 url;md5;hash，校验可下载且 md5 一致"""
    if not spider:
        return False, "配置里没有 spider"
    parts = spider.split(";")
    url = parts[0]
    want = parts[2] if len(parts) >= 3 else ""
    try:
        t0 = time.time()
        _, data = get(url, timeout=60)
        if want:
            got = hashlib.md5(data).hexdigest()
            if got != want:
                return False, f"jar md5 不符（{got[:8]}… != {want[:8]}…）"
        return True, f"jar 可用 {len(data)//1024} KB / {int((time.time()-t0)*1000)}ms"
    except Exception as e:
        return False, f"jar 下载失败 {type(e).__name__}"


def test_cms(it, word="庆余年", attempts=3):
    last = None
    for i in range(attempts):
        r = _test_cms_once(it, word)
        if r["ok"]:
            return r
        last = r
        if i + 1 < attempts:
            time.sleep(2 + 2 * i)   # 网络抖动 / 海外 IP 偶发 403 时重试
    last["reason"] += f"（重试{attempts}次）"
    return last


def _test_cms_once(it, word):
    api = it["api"].rstrip("?&")
    url = f"{api}?ac=videolist&wd={urllib.parse.quote(word)}"
    t0 = time.time()
    try:
        st, body = get(url, timeout=20)
    except Exception as e:
        return {**it, "ok": False, "reason": f"接口异常 {type(e).__name__}", "latency": int((time.time()-t0)*1000)}
    dt = int((time.time() - t0) * 1000)
    if st != 200:
        return {**it, "ok": False, "reason": f"HTTP {st}", "latency": dt}
    try:
        j = json.loads(body.decode("utf-8", "ignore"))
    except Exception:
        return {**it, "ok": False, "reason": "返回非 JSON", "latency": dt}
    lst = j.get("list") or []
    if not lst:
        return {**it, "ok": False, "reason": "搜索无结果", "latency": dt}

    play_url = ""
    for vod in lst[:5]:
        raw = (vod.get("vod_play_url") or "").replace("$$$", "#").replace("##", "#")
        for seg in raw.split("#"):
            if "$" in seg and seg.split("$", 1)[1].strip().startswith("http"):
                play_url = seg.split("$", 1)[1].strip()
                break
        if play_url:
            break
    if not play_url:
        return {**it, "ok": False, "reason": "无播放地址（依赖解析或网盘）", "latency": dt}

    try:
        req = urllib.request.Request(play_url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=12, context=ctx) as r:
            head = r.read(2048).decode("utf-8", "ignore")
        note = "m3u8 可播" if "#EXTM3U" in head else "直链可访问"
    except Exception as e:
        return {**it, "ok": False, "reason": f"播放地址打不开 {type(e).__name__}", "latency": dt}
    return {**it, "ok": True, "reason": note, "latency": dt}


def build():
    items, tail = load_sources()
    print(f"合并去重后共 {len(items)} 个站点（CMS {sum(1 for i in items if i['type']==1)} / spider {sum(1 for i in items if i['type']==3)}）")

    kept, dropped = [], []
    for it in items:
        (dropped if banned(it["name"], it["api"]) else kept).append(it)
    for d in dropped:
        d["reason"] = "网盘/登录/工具类"
    print(f"剔除网盘登录/工具类 {len(dropped)} 个，待测 {len(kept)} 个")

    # spider jar 校验
    spider_ok, spider_note = check_spider(tail.get("spider", ""))
    print(f"spider jar: {spider_ok} - {spider_note}")

    cms = [i for i in kept if i["type"] == 1]
    spd = [i for i in kept if i["type"] == 3]

    if not cms:
        sys.exit("源1 一个 CMS 接口都没拿到，保留上一版 tvbox.json 不覆盖")

    results = []
    with ThreadPoolExecutor(max_workers=10) as ex:
        results.extend(ex.map(test_cms, cms))
    for s in spd:
        s["ok"] = spider_ok
        s["reason"] = "spider 站点，jar 校验通过（需客户端内实测）" if spider_ok else f"spider 不可用：{spider_note}"
        s["latency"] = -1
        results.append(s)

    valid = [r for r in results if r["ok"]]
    invalid = [r for r in results if not r["ok"]]
    valid.sort(key=lambda x: (x["type"] != 1, x["latency"] if x["latency"] >= 0 else 9e9))

    sites = []
    for i, r in enumerate(valid, 1):
        if r["type"] == 1:
            sites.append({"key": f"cms{i:02d}", "name": r["name"], "type": 1, "api": r["api"],
                          "searchable": 1, "quickSearch": 1, "filterable": 1, "ext": ""})
        else:
            s = {"key": r["key"], "name": r["name"], "type": 3, "api": r["api"],
                 "searchable": r.get("searchable", 1), "quickSearch": r.get("quickSearch", 1),
                 "changeable": r.get("changeable", 1)}
            if r.get("ext") not in (None, ""):
                s["ext"] = r["ext"]
            if r.get("style"):
                s["style"] = r["style"]
            if r.get("genre"):
                s["genre"] = r["genre"]
            sites.append(s)

    cfg = {"sites": sites}
    if tail.get("spider"):
        cfg["spider"] = tail["spider"]
    for k in ("lives", "parses", "doh", "rules"):
        if tail.get(k):
            cfg[k] = tail[k]

    with open(os.path.join(HERE, "tvbox.json"), "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)

    report = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "sources": {"jin18": SRC1, "aowu": SRC2},
        "spider": {"ok": spider_ok, "note": spider_note},
        "total_merged": len(items),
        "dropped": dropped,
        "valid": valid,
        "invalid": invalid,
    }
    with open(os.path.join(HERE, "report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)

    print(f"\n有效 {len(valid)} 个（CMS 实测 {sum(1 for v in valid if v['type']==1)} / spider {sum(1 for v in valid if v['type']==3)}），失效 {len(invalid)} 个")
    print("=== CMS 实测可用 ===")
    for r in valid:
        if r["type"] == 1:
            print(f"  [{r['latency']:>5}ms] {r['name']}: {r['api']}")
    print("=== 失效 ===")
    for r in invalid:
        print(f"  {r['name']}: {r['reason']}")
    return cfg


if __name__ == "__main__":
    build()