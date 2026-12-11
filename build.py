#!/usr/bin/env python3
"""抓取公开港台/央视/卫视直播源，测试可用性与清晰度，生成 APTV 可用的 M3U。

用法:
  python3 build.py              # 直连测试（模拟大陆无代理环境）
  python3 build.py --use-proxy  # 使用环境变量中的代理测试
仅依赖 Python 标准库 + ffprobe（用于无 RESOLUTION 信息的流探测清晰度）。
"""
import argparse, concurrent.futures as cf, ipaddress, json, os, re, subprocess, sys, time
import urllib.parse, urllib.request

# 源列表：(路径, 默认分组, 最少条目数)。只取 iptv-org 公开汇总；镜像按顺序回退。
# 最少条目数用于识别镜像返回的残缺/过期文件，约为当前条目数的一半。
SOURCES = [("streams/hk.m3u", "香港", 10), ("streams/tw.m3u", "台湾", 25), ("streams/cn.m3u", "cn", 250)]
MIRRORS = ["https://raw.githubusercontent.com/iptv-org/iptv/master/",
           "https://fastly.jsdelivr.net/gh/iptv-org/iptv@master/"]
EPG_URL = "https://epg.112114.xyz/pp.xml"
LOGO_URL = "https://live.fanmingming.cn/tv/{}.png"  # 大陆可访问的台标库，按中文/标准名命名
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15"

# 排除：付费平台转播、私人代理/酒店 IPTV 等非官方来源（裸 IP 主机另行排除）
DENY = re.compile(r"(/mytv/|sason\.top|jdshipin|eu\.org|freem3u|bkpcp|github\.io|pdtvhd|\.php|key=txiptv)", re.I)
GROUP_ORDER = ["香港", "台湾", "央视", "卫视"]


def opener(use_proxy):
    return urllib.request.build_opener() if use_proxy else urllib.request.build_opener(urllib.request.ProxyHandler({}))


def fetch(op, url, headers=None, timeout=8, limit=2_000_000):
    req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
    with op.open(req, timeout=timeout) as r:
        return r.geturl(), r.read(limit)


def parse_m3u(text, default_group):
    items, cur, opts = [], None, []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#EXTINF"):
            i = line.rfind('",')  # 名称在最后一个属性引号之后
            head, name = (line[:i + 1], line[i + 2:]) if i >= 0 else line.rsplit(",", 1)
            attrs = dict(re.findall(r'([\w-]+)="([^"]*)"', head))
            cur, opts = {"raw_name": name.strip(), "attrs": attrs, "group": default_group}, []
        elif line.startswith("#EXTVLCOPT") and cur:
            opts.append(line)
        elif line and not line.startswith("#") and cur:
            cur["url"], cur["opts"] = line, opts
            items.append(cur)
            cur = None
    return items


def clean_name(raw):
    n = re.sub(r"\[[^\]]*\]|\((\d{3,4}[pi])\)", "", raw).strip()
    cjk = re.search(r"\(([^)]*[\u4e00-\u9fff][^)]*)\)", n)  # "RTHK TV 31 (港台電視31)" -> 港台電視31
    if cjk:
        n = cjk.group(1)
    n = re.sub(r"\s+", " ", n).strip()
    m = re.match(r"CCTV[- ]?(\d+\+?|4K|8K)", n, re.I)  # CCTV-5+ 体育赛事 -> CCTV5+（与 EPG 一致）
    return f"CCTV{m.group(1).upper()}" if m else n


def classify(it):
    if it["group"] != "cn":
        return it["group"]
    n = it["name"]
    if n.upper().startswith("CCTV"):
        return "央视"
    if "卫视" in n:
        return "卫视"
    return None


def allowed(url):
    p = urllib.parse.urlparse(url)
    if p.scheme not in ("http", "https") or DENY.search(url):
        return False
    try:
        ipaddress.ip_address(p.hostname or "")
        return False  # 裸 IP 多为运营商内网/私人转播
    except ValueError:
        return True


def ffprobe_height(url, opts, use_proxy):
    env = dict(os.environ)
    if not use_proxy:
        for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
            env.pop(k, None)
    cmd = ["ffprobe", "-v", "error", "-rw_timeout", "8000000", "-user_agent", UA,
           "-select_streams", "v:0", "-show_entries", "stream=height", "-of", "json", url]
    try:
        out = subprocess.run(cmd, capture_output=True, timeout=20, env=env).stdout
        return int(json.loads(out or b"{}").get("streams", [{}])[0].get("height") or 0)
    except Exception:
        return 0


def check(it, use_proxy, min_height):
    op = opener(use_proxy)
    hdr = {}
    for o in it["opts"]:
        if "http-referrer=" in o:
            hdr["Referer"] = o.split("=", 1)[1]
        if "http-user-agent=" in o:
            hdr["User-Agent"] = o.split("=", 1)[1]
    t0 = time.time()
    try:
        final, body = fetch(op, it["url"], hdr)
        text = body.decode("utf-8", "ignore")
        height = 0
        if "#EXT-X-STREAM-INF" in text:
            vs = re.findall(r"#EXT-X-STREAM-INF:([^\n]*)\n\s*([^\s#][^\n]*)", text)
            best = max(vs, key=lambda v: int((re.search(r"RESOLUTION=\d+x(\d+)", v[0]) or [0, 0])[1]))
            height = int((re.search(r"RESOLUTION=\d+x(\d+)", best[0]) or [0, 0])[1])
            final, body = fetch(op, urllib.parse.urljoin(final, best[1].strip()), hdr)  # 确认子播放列表可取
            text = body.decode("utf-8", "ignore")
        if text.lstrip().startswith("#EXTM3U"):
            segs = [l.strip() for l in text.splitlines() if l.strip() and not l.startswith("#")]
            if not segs:
                return None
            fetch(op, urllib.parse.urljoin(final, segs[-1]), hdr, limit=65536)  # 确认切片可下载
        latency = time.time() - t0
        if not height:
            height = ffprobe_height(it["url"], it["opts"], use_proxy)
        if height < min_height:
            return geo_fallback(it, min_height)
        return {**it, "height": height, "latency": round(latency, 2)}
    except Exception:
        return geo_fallback(it, min_height)


def geo_fallback(it, min_height):
    # 标注 [Geo-blocked] 的官方源只限当地 IP，测试机不在当地时无法验证：按源标注的清晰度保留
    hint = re.search(r"\((\d{3,4})[pi]\)", it["raw_name"])
    if "[Geo-blocked]" in it["raw_name"] and hint and int(hint.group(1)) >= min_height:
        return {**it, "height": int(hint.group(1)), "latency": 99.0, "unverified": True}
    return None


def load_sources(use_proxy):
    op, items = opener(True), []  # 拉取源列表总是允许走代理（大陆直连 GitHub 不稳定）
    for path, group, min_n in SOURCES:
        for m in MIRRORS * 2:  # 每个镜像最多试两轮
            try:
                got = parse_m3u(fetch(op, m + path, timeout=30)[1].decode("utf-8", "ignore"), group)
                if len(got) < min_n:
                    raise ValueError(f"仅 {len(got)} 条，疑似残缺")
                items += got
                break
            except Exception as e:
                print(f"  拉取失败 {m + path}: {e}", file=sys.stderr)
        else:
            sys.exit(f"源 {path} 全部拉取失败，终止以免生成残缺订阅")
    return items


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--use-proxy", action="store_true", help="测试时使用环境变量代理")
    ap.add_argument("--min-height", type=int, default=720)
    ap.add_argument("--out", default="aptv.m3u")
    a = ap.parse_args()

    items = load_sources(a.use_proxy)
    for it in items:
        it["name"] = clean_name(it["raw_name"])
        it["group"] = classify(it)
    cand = [it for it in items if it["group"] and allowed(it["url"])]
    print(f"源条目 {len(items)}，过滤后候选 {len(cand)}，开始测试（{'代理' if a.use_proxy else '直连'}）…")

    with cf.ThreadPoolExecutor(16) as ex:
        ok = [r for r in ex.map(lambda i: check(i, a.use_proxy, a.min_height), cand) if r]

    best = {}  # 同名频道只保留清晰度最高、延迟最低的一条
    for r in ok:
        k = (r["group"], r["name"].lower())
        if k not in best or (r["height"], -r["latency"]) > (best[k]["height"], -best[k]["latency"]):
            best[k] = r
    chans = sorted(best.values(), key=lambda r: (GROUP_ORDER.index(r["group"]), r["name"]))

    def logo(name):  # 台标库没有的频道不写 tvg-logo，避免 APTV 显示破图
        url = LOGO_URL.format(urllib.parse.quote(name))
        try:
            fetch(opener(True), url, timeout=8, limit=1)
            return url
        except Exception:
            return ""
    with cf.ThreadPoolExecutor(16) as ex:
        logos = list(ex.map(lambda r: logo(r["name"]), chans))

    lines = [f'#EXTM3U x-tvg-url="{EPG_URL}"']
    for r, lg in zip(chans, logos):
        lines.append(f'#EXTINF:-1 tvg-id="{r["name"]}" tvg-name="{r["name"]}" '
                     f'tvg-logo="{lg}" group-title="{r["group"]}",{r["name"]}')
        lines += r["opts"] + [r["url"]]
    open(a.out, "w", encoding="utf-8").write("\n".join(lines) + "\n")

    report_out = "report.tsv" if a.out == "aptv.m3u" else re.sub(r"\.m3u8?$", "", a.out) + ".tsv"
    report = [f"{r['group']}\t{r['name']}\t{r['height']}p\t{'未验证(限当地IP)' if r.get('unverified') else str(r['latency']) + 's'}\t{r['url']}" for r in chans]
    open(report_out, "w", encoding="utf-8").write("\n".join(report) + "\n")
    print(f"可用 {len(ok)} 条，去重后 {len(chans)} 个频道 -> {a.out}")
    for g in GROUP_ORDER:
        print(f"  {g}: {sum(r['group'] == g for r in chans)}")


if __name__ == "__main__":
    main()
