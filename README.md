# 龙虎榜历史查询（云端版）

每个交易日收盘后由 **GitHub Actions 云端定时抓取**东方财富龙虎榜数据，发布到 **GitHub Pages** 静态查询页，**不依赖任何个人电脑**。

- 查询页：https://34125030.github.io/lhb-daily/
- 数据源：东方财富 datacenter 公开接口（`RPT_DAILYBILLBOARD_DETAILS` / `RPT_ORGANIZATION_TRADE_DETAILS` / 买卖席位明细）

## 目录

| 路径 | 说明 |
| --- | --- |
| `fetch_lhb.py` | 纯标准库抓取脚本：取数 → 生成 `docs/data/d{date}.json`、`index.json`、`hist.json`；退出码 9 = 连不上东财 `[NET_FAIL]`，0 = 成功或当日无数据 `[NO_DATA]` |
| `docs/index.html` | 静态查询页（按日期看榜单 / 机构 / 买一集中度≥50% / 同席多股；点行看席位明细；个股上榜历史） |
| `docs/data/` | 站点数据：`index.json`（日期索引+每日 KPI）、`dYYYY-MM-DD.json`（当日明细）、`hist.json`（个股上榜历史） |
| `.github/workflows/lhb.yml` | 定时（UTC 10:30 周一至周五 = 北京 18:30；UTC 01:00 周六 = 北京 09:00 兜底）+ 手动 `Run workflow`（可填 `date` 补指定日期） |

## 手动补某一天

仓库页面 → Actions → `lhb-daily` → **Run workflow** → date 填 `YYYY-MM-DD`（留空 = 今天）→ Run。
跑完数据自动提交并重新部署 Pages；重复跑同一天幂等（覆盖同日期数据，不重复）。

## 口径

- 净额＝龙虎榜买入额−卖出额；占成交额＝净额÷当日成交额；买一集中度＝第一大买入席位÷买榜席位合计
- 机构净买入＝观察项（历史次日胜率不足五成，不作为买入信号）；机构净卖出＝更可靠的风险提示
- 2026 年历史数据由本地历史表回补：早期席位为大额口径（不含全量明细），买一集中度与机构买卖明细缺失处页面显示 `—`

## 注意

- 仓库需保持 Public；GitHub 对长期无活动的仓库会自动停用定时任务，workflow 每天提交数据即是活动
- 定时任务（schedule）在整点高负载时可能延迟数分钟到数十分钟；需要确定性时用 `Run workflow` 手动触发
