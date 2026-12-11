# hk-tv-source

从 [iptv-org](https://github.com/iptv-org/iptv) 公开列表抓取香港、台湾、央视、卫视直播源，测试可用性和清晰度（≥720p），生成 APTV 可用的 M3U。GitHub Actions 每天北京时间 06:00 自动更新。

## 订阅地址

- 镜像（大陆直连更稳）：`https://fastly.jsdelivr.net/gh/louis6679-byte/hk-tv-source@main/aptv.m3u`
- 原始：`https://raw.githubusercontent.com/louis6679-byte/hk-tv-source/main/aptv.m3u`

EPG 已写在 M3U 头部（`https://epg.112114.xyz/pp.xml`），APTV 会自动加载。

## 说明

- **香港频道（港台电视、HOY）只限香港 IP**：APTV 所在设备需要走香港节点代理。这些源在测试机上验证不了，按源标注的清晰度保留，`report.tsv` 里标记为“未验证”。
- 只收官方或公开免费的源；付费平台转播、裸 IP、私人代理源一律排除（见 `build.py` 里的 `DENY`）。
- `report.tsv` 列出每个频道的分辨率、延迟和地址。

## 本地运行

```bash
python3 build.py              # 直连测试
python3 build.py --use-proxy  # 用环境变量代理测试
```

依赖：Python 3.10+、ffprobe（ffmpeg）。
