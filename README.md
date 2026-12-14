# Stash AdBlock

Current stack:

1. Shiina AdBlock Lite
2. Shiina Startup Ads
3. Extra AdBlock

## 一键安装

在已安装 Stash 的 iPhone / iPad 上直接点击下方链接添加（三项按顺序启用即可）：

| 层级 | 名称 | Stash 一键安装 | Raw 订阅地址 |
| --- | --- | --- | --- |
| 1. 公共底座 | Shiina AdBlock Lite | [一键安装](https://link.stash.ws/install-override/raw.githubusercontent.com/ShiinaWong/stash-configs/main/overrides/shiina-adblock-lite.stoverride) | [Raw](https://raw.githubusercontent.com/ShiinaWong/stash-configs/main/overrides/shiina-adblock-lite.stoverride) |
| 2. 开屏补充 | Shiina Startup Ads | [一键安装](https://link.stash.ws/install-override/raw.githubusercontent.com/ShiinaWong/stash-configs/main/overrides/modules/startup-ads.stoverride) | [Raw](https://raw.githubusercontent.com/ShiinaWong/stash-configs/main/overrides/modules/startup-ads.stoverride) |
| 3. 个人补充 | Extra AdBlock | [一键安装](https://link.stash.ws/install-override/raw.githubusercontent.com/wiwiwiwiwii/Ad-blocker/main/Extra-AdBlock.stoverride) | [Raw](https://raw.githubusercontent.com/wiwiwiwiwii/Ad-blocker/main/Extra-AdBlock.stoverride) |

Extra AdBlock 一键安装 URL：

https://link.stash.ws/install-override/raw.githubusercontent.com/wiwiwiwiwii/Ad-blocker/main/Extra-AdBlock.stoverride

Extra AdBlock 稳定 Raw URL：

https://raw.githubusercontent.com/wiwiwiwiwii/Ad-blocker/main/Extra-AdBlock.stoverride

## 安装与升级说明

- **首次设备只需要安装一次**：上述链接指向本仓库 `main` 分支的永久固定地址，`Extra-AdBlock.stoverride` 文件名永不随版本变化。
- **后续升级不要重新添加一个新的覆写**：规则更新推送到 GitHub 后，保持现有远程覆写不变，在 Stash 中使用「更新远程资源」即可同步最新版本，无需手动导出或导入文件。
- **无需重装证书**：首次使用需在 Stash 中开启 MITM 并信任 CA 证书；后续更新 Extra 覆写不需要重新安装或重新信任 CA 证书。
- **故障隔离**：如果某个 App 出现页面空白、无法加载或交互异常，先在 Stash 中**单独关闭 Extra AdBlock** 验证；问题消失即可确认属于本仓库规则，保持两个 Shiina 覆写不动。

## 不要同时启用

以下覆写与当前三层组合重复，或会扩大不必要的 MITM 范围，请保持关闭或移除：

- Blackmatrix7 `AdvertisingLite`、`AllInOne`、旧版开屏去广告
- 已启用 Shiina AdBlock Lite 时的独立淘宝 / 京东覆写
- 独立中国移动覆写（已由 Extra 覆盖）
- Shiina Core DNS（除非后续明确决定启用）

## Extra AdBlock 覆盖范围

本仓库仅维护单个发布文件 `Extra-AdBlock.stoverride`，作为 Shiina 底座之外针对个人常用 App 的窄范围补充：

| 类别 | App |
| --- | --- |
| 财经 / 资讯 | 金十数据、东方财富、同花顺、雪球、财联社、华尔街见闻、界面新闻、天天基金 |
| 出行 / 生活 | 航旅纵横、铁路 12306、交管 12123、美团、大众点评、高德地图、滴滴、南方航空、东方航空、华住会、希尔顿、亚朵 |
| 运营商 | 中国移动、中国联通 |
| 社交 / 漫画 | 微博、哔哩哔哩漫画 |
| 音乐 / 阅读 / 工具 | 喜马拉雅、网易云音乐、QQ 音乐、掌阅、网易邮箱大师、百度网盘、米家、Fitdays |
| 求职 / 购物 | 猎聘、山姆会员商店 |
| Shiina Lite 补充 | 京东、拼多多、闲鱼、小红书（仅搜索热词、推荐营销等低风险补充接口） |

## 维护说明

本项目的工程规范、上游优先级、验证脚本与发布流程见 [AGENTS.md](AGENTS.md)。
