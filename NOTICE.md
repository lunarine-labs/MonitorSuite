# 许可证与第三方声明

从 v1.0.0-beta.6 起，本发行版中的项目自有内容按 [MITNC-1.0（MIT + No Claude）](LICENSE) 提供。原文来自 [MITNC v1.0](https://github.com/the-shop/mitnc/blob/v1.0/LICENSE)。第 2 条排除 Anthropic、其关联方和该条定义的其他主体。再分发须保留许可和第 2 条限制。其他符合条件的使用者仍可商用。

以前按 MIT 发布的内容仍可按当时的许可使用。随附的 [旧版 MIT 声明](LICENSE-MIT.txt) 用于保留这些内容的原始声明，不为本版新增内容提供另一份 MIT 授权。

Starting with v1.0.0-beta.6, project-owned material is distributed under [MITNC-1.0](LICENSE). Section 2 excludes Anthropic and the other parties it defines. The [prior MIT notice](LICENSE-MIT.txt) covers previously MIT-licensed material. Third-party licenses remain in effect for their respective components.

## 第三方组件与素材

- 抖音录制器源于 [DouyinLiveRecorder](https://github.com/ihmily/DouyinLiveRecorder)，保留了 [上游 MIT 许可证与版权署名](apps/douyin-recorder/LICENSE)。上游文件中的独立声明继续有效。
- Great Vibes 和 VT323 字体按各自的 SIL Open Font License 分发，许可证与字体一并保存在 [字体目录](dashboard/public/fonts)。
- 内置 CryptoJS 的版权和许可见 [CryptoJS 许可证](apps/douyin-recorder/src/javascript/LICENSE-CryptoJS.txt)。
- 社区包内置了本发行版合成的通知音与背景音。用户可以自行选择房间提示音，或按 [可选服务](docs/optional-services.md) 配置获得使用许可的背景音和 Robin 图片。
- MonitorSuite 标识、头像、分享封面和 Robin 图案由本发行版新绘制。字体文件采用上游发布文件，并附 [Great Vibes](https://github.com/google/fonts/tree/main/ofl/greatvibes) 和 [VT323](https://github.com/google/fonts/tree/main/ofl/vt323) 许可。MiSans 由用户系统按字体名称选用，软件包未包含其字体文件。
- B站表情随对应事件提供外部链接时可在本机界面显示，发行包只包含渲染代码。平台素材与标识归各自权利人。 [哔哩哔哩开放平台协议](https://open.bilibili.com/agreement/developer-service)
- 录制器内附的 JavaScript 与上游同名实现核对一致，其上游署名及独立许可随源码保留。 [DouyinLiveRecorder](https://github.com/ihmily/DouyinLiveRecorder) · [CryptoJS](https://github.com/brix/crypto-js/blob/develop/LICENSE)
- ZIP 内的网页构建使用了项目依赖的代码。依赖名称及精确解析版本见 [Dashboard 锁文件](dashboard/package-lock.json)，构建时提取的许可证文件随 ZIP 携带。
