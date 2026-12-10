# 东京往返机票缓存价

GitHub Actions 每天日本时间 7:00、12:00、19:00 运行，调用 Travelpayouts（Aviasales）Data API 抓取缓存价，生成静态页面发布到 GitHub Pages。

## 页面

| 标签 | 内容 |
|------|------|
| 指定城市 | 大连、沈阳、香港：最低往返价、日期、航空公司、转机次数，加未来 6 个月每月最低价 |
| 推荐目的地 | 台湾、新加坡、马来西亚、北海道、冲绳：按地区列出城市，按价格排序。不在 `probe` 里的城市标「新发现」 |
| 最低价排行 | 推荐目的地中最便宜的 10 个 |
| 长假 | `config.json` 的 `holidays` 中开始日在 242 天以内的长假。显示每个目的地的最低价和需请假天数 |

## 每年维护长假

- 春节：只填 `eve`（除夕）。去程自动设为除夕前一周的周六〜除夕前 3 天，返程设为除夕下一周的周六、周日、周一。
- 元旦、GW、十一：填 `start`、`end`。去程最早为 `start` 前 `lead_max_days` 天，返程为 `end` 加 `return_offsets`。十一在国务院公布放假安排后修改，改完把 `confirmed` 设为 `true`（`false` 的长假在页面上标「日期待确认」）。
- `jp_days_off`：日本的公休日和公司的年末年始假期（例：12/30、12/31），用来计算请假天数。每年补上下一年的日期。

条件：停留 5〜15 天、未来 6 个月、1 名成人、日元、只看去回都直飞（`direct_only`）。修改 `config.json` 即可调整。

- `airline_names`：公开航空公司表里名字有误的代码，在这里写正确名字（例：`TW` → `T'way Air`）。
- 仓库连续 60 天没有提交，定时任务会被 GitHub 停用。workflow 在最后一次提交超过 30 天时会自动提交 `.keepalive` 文件，防止被停用。

## 初次设置

1. 在 Travelpayouts 注册，在 API 页面复制 token。
2. 在 GitHub 新建 public 仓库，push 本文件夹。
3. 在仓库 Settings → Secrets and variables → Actions 中，新建 `TRAVELPAYOUTS_TOKEN`。
4. 在 Settings → Pages 中，Source 选 `GitHub Actions`。
5. 在 Actions → update-prices 中点 `Run workflow`，手动运行一次。完成后打开 `https://<用户名>.github.io/<仓库名>/`。

## 本地预览（不联网）

```
python fetch.py --mock
python -m unittest test_fetch
```

`site/index.html` 是用假数据生成的页面。
