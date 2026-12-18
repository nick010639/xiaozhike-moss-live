# 同款 C3 编译与恢复

Red Skill 包只分发源码。首次安装和从纯语音版升级到跟手版时要编译。仅改角色、重配网络不用编译。

## 自动准备

同款硬件包括 ESP32-C3 SuperMini 4 MB、原生 USB Serial/JTAG、INMP441 左声道、MAX98357A 与 SSD1306 128×64。已知硬件不同请先读[适配说明](adapt.md)。

| 接线 | GPIO |
| --- | --- |
| 麦克风和功放共用 BCLK / WS | 7 / 10 |
| 麦克风数据 / 喇叭数据 | 20 / 21 |
| 屏幕 SDA / SCL | 0 / 1 |
| 红外左 / 右，低电平有效 | 4 / 3 |
| 水平 / 俯仰舵机信号 | 5 / 6 |

- 由助手检查 64 位 Python 3.11 和乐鑫 [ESP-IDF 6.0.2](https://docs.espressif.com/projects/esp-idf/en/v6.0.2/esp32c3/get-started/index.html) 的 C3 工具链。Windows 已激活 IDF 环境可用 --prepare --build idf。若 IDF Python 与准备工程的 Python 不同，用 Python 3.11 的绝对路径启动 setup.py，它会优先使用 IDF_PYTHON_ENV_PATH 下的编译解释器。
- Windows 上有已配置的 WSL 且存在 ~/esp/esp-idf/export.sh 时用 --prepare --build wsl。WSL 仅用于编译，串口配网和运行留在 Windows。其他安装路径按下一节拆分命令。
- --prepare 在工程内安装依赖并校验约 33 MB 的[中文唤醒模型](https://k2-fsa.github.io/sherpa/onnx/kws/pretrained_models/)。--model 可传官方 tar.bz2。仅离线演练可省去 --build 并用 --model skip。退出码 2 说明模型未就绪，需在工程的虚拟环境运行 models.py 后再准备安装。
- 准备失败可在原指令上加 --resume 继续。已改动源码的工程不覆盖。不要关闭 TLS 或完整性检查。--prepare --build 只编译和验证。明确要求给机器人安装实时语音时，助手在命令末尾加 --install-robot，验证通过后自动弹窗。演练可改用 --no-launch。仅导入 Skill 时不执行任何工程命令。

## 分步恢复

1. 在已生成的工程目录中激活对应 ESP-IDF 6.0.2 后运行 `python -B -X utf8 build_c3.py`。在 WSL 中运行 `python3 -B build_c3.py`。临时编译目录要用纯英文路径。脚本只处理 --board c3 工程，校验芯片、容量、分区、纸板版和跟手标识，在 images/c3 保存三段镜像与源码摘要。发现不匹配的旧镜像请用新工程。
2. 回到 Windows 工程目录，运行 `.\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests -v`。确认 test_real_esptool_in_memory 和 test_install_from_detection_to_reboot_with_no_confirmation_input 通过，未跳过。测试使用模拟设备和本机回环，不访问串口、不调用 MOSS。
3. 可用 C++17 编译并执行 tests/follow_test.cpp，验证消抖、方向、限位、搜索和回中。不把 .private、私人角色信息、录音或编译镜像重新打进技能。
4. 用户要求安装时，若刚才分步编译完成或未能弹窗，由助手在已通过检验的同款 C3 工程目录运行 `.\.venv\Scripts\python.exe -B -X utf8 window.py install`。使用用户的 Windows 桌面会话，不通过 WSL、隐藏进程或输入管道填写凭据。仅在收到就绪信号后告诉用户窗口已经打开。窗口已打开就不要重复启动。
5. 已经写入固件后遇到配网问题时，改用 `window.py wifi`，不能自动重复擦写。其他使用方式见[现场操作](run.md)。
