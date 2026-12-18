# 硬件适配

电脑中转通用的前提是设备使用本工程的配对握手、纸板角色 P 和双向音频帧。已有其他聊天固件的板子不能直接接入。电脑端可先准备，板端独立核实。

## ESP32-S3

1. 在工程生成前选择 --board s3。核对具体板子型号和厂商引脚图、Flash 容量和模式、PSRAM、USB 接口、板载占用、麦克风左右声道、功放和屏幕。请用户提供实际接线表或清晰照片，不能猜。模板基于 ESP-IDF 6.0.2，要求可用的原生 USB Serial/JTAG、适合默认 DIO 的 4/8/16 MB Flash、INMP441 左声道和 MAX98357A 共用时钟、SSD1306 128×64。在只引出 USB 转串口、不同 Flash 模式、不同编解码器、彩屏或摄像头占用脚的板子上，先针对实物修改对应驱动和配置。
2. 仅在资料明确后，在工程中创建 s3.json。以下是字段定义，所有引脚必须替换为已核对整数，reserved 填全部板载占用的 GPIO 数组。模板故意保留空值，不能直接运行。

```json
{
  "board": "",
  "target": "esp32s3",
  "flash_mb": null,
  "usb": "serial-jtag",
  "mic": "INMP441",
  "amp": "MAX98357A",
  "mic_channel": "left",
  "display": "SSD1306-128x64",
  "pins": {"bclk":null,"ws":null,"mic_data":null,"amp_data":null,"sda":null,"scl":null},
  "reserved": null
}
```

3. 用工程 Python 运行 `.\.venv\Scripts\python.exe -B -X utf8 port_s3.py s3.json`。脚本生成 port-s3 目录，不修改原 C3 工程。使用保守引脚子集，按 [乐鑫 S3 GPIO 文档](https://docs.espressif.com/projects/esp-idf/en/stable/esp32s3/api-reference/peripherals/gpio.html) 和具体板图二次核对。屏蔽了 USB 19/20、存储总线、启动绑带脚等。校验通过不代表板载引脚空闲。
4. 进入独立的 port-s3 源码目录，使用已激活的 ESP-IDF 6.0.2 在全新构建目录执行 `idf.py -DIDF_TARGET=esp32s3 -DPAPERBOT_EDITION=paper build`。如果工具链不能处理中文路径，用纯英文临时目录只复制 port-s3 源码再构建。检查 sdkconfig 的实际目标、容量和 build/flash_args。缺少目标工具链时明确报告，不能切换到 C3 继续。
5. S3 仅生成独立语音源码，不导出 C3 安装入口。C3 的红外和舵机引脚在 S3 上禁用。需要跟手时先按实际板图单独分配两路红外和两路舵机，核对供电、方向、限位及与音频和屏幕的冲突后另行编译验证。不要套用 C3 镜像。S3 实机通过独立适配验证并能响应纸板版协议后，可用日常入口选 1 配网。

## 其他硬件与源码

改线 C3、非标准板、未知板先选择 --board unknown。仅复用中转和固件模板，检查 firmware/main/audio.c、oled.cpp、main.c 的音频接口、屏幕、USB 串口、Wi-Fi 及配对协议。没有匹配的编译验证前不写入。同步帧见 audio.h，16 kHz，单声道 16 位 PCM，设备每 10 ms 上报麦克风、播放参考和播放游标。保持握手角色 P，只有兼容协议才能使用本中转。

改线的 C3 也要核对 follow.cpp 中的四个固定引脚与 follow_core.h 中的运动范围。未适配前不要运行同款固件。原接线的 C3 按[本机编译](build.md)和[现场操作](run.md)使用。
