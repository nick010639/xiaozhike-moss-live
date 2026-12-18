# 小纸壳机器人 · MOSS 实时语音

B 站视频教程配套 Skill，适用于 Windows 和原接线的 ESP32-C3 SuperMini 4 MB 小纸壳机器人。支持实时对话、插话打断、本地唤醒和头部跟手。

**[下载教程用的 Skill 压缩包 · v0.3.2](https://github.com/nick010639/xiaozhike-moss-live/releases/download/v0.3.2/xiaozhike-moss-live.zip)**　·　[查看文件校验值](./SHA256SUMS.txt)

请下载文件名为 `xiaozhike-moss-live.zip` 的附件。GitHub 自动生成的 Source code 压缩包包含整个仓库，目录结构与教程不同。

## 跟着视频操作

1. 在 Windows 电脑上打开支持本地运行命令和安装 Skill 的 AI 编程工具。把下载的 ZIP 发给它，输入下面这句话。

   > 安装这个 Skill。

   这一步只安装 Skill。若工具要求重新加载技能，按提示重新打开对话。

2. 等技能安装完成，再发第二句话。

   > 给我的小纸壳机器人安装 MOSS 实时语音。

   助手会准备依赖、唤醒模型和固件。通过本地检查后，电脑自动打开安装与配网窗口。

3. **安装会整片擦除原固件、网络设置和板上校准，不做备份。** 确认使用同款接线，关闭外接电源，只用 USB 数据线连接目标板。在本机窗口输入与电脑互通的 2.4 GHz Wi-Fi 名称和密码。密码明文显示，录屏时请遮挡。填完密码按回车即开始安装。

4. 依照原机说明恢复正常工作供电。若电脑没有配置密钥，在本机隐藏输入框粘贴自己的 [MOSS API Key](https://platform.moss.cn/app/api-keys)。不要把密钥发给 AI 或贴到评论区。

5. 等窗口显示已连接和待机后，说“你好，小纸壳，给我讲个故事”。试试在它讲话时插一句“等一下，换成企鹅当主角”。

## 使用提示

- 语音聊天需要电脑中转保持运行。仅在可信局域网使用，局域网音频未加密。唤醒时会把唤醒前后几秒及对话音频发给 MOSS，可能产生费用。
- 改名字、中文唤醒词、性格、音色或重新配网无需重刷。写入校验成功后如配网失败，直接说“只给小纸壳重新配网，不要刷机”。
- 本包提供源码，完整部署需要 Python 3.11 x64、ESP-IDF 6.0.2 和网络连接。ESP32-S3 仅提供语音源码适配，改线板和 S3 请先核对硬件，不要刷入原版 C3 固件。

[现场操作与常见问题](./xiaozhike-moss-live/references/run.md) · [接线与编译](./xiaozhike-moss-live/references/build.md) · [其他硬件适配](./xiaozhike-moss-live/references/adapt.md)
