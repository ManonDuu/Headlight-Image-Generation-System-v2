# 车灯生图系统 2.0.0（五模块反代版）：Mac 安装步骤

适用于 Mac。包含 5 个模块：01 参考图卖点重构、02 产品替换、03 整套亚马逊附图、04 产品精修建模渲染、05 自由生图。
Windows 目前没有做安装或运行验证，下面的命令不能保证在 Windows 上直接运行。

每台电脑都用自己的 Cockpit 和自己的密钥，不能共用别人电脑上的 `127.0.0.1`。

## 1．先装好 Cockpit Tools

安装 Cockpit Tools，并用**你自己的 ChatGPT 账号**登录。确认 Cockpit 已启动，本机反代地址是 `http://127.0.0.1:62037/v1`（以你的 Cockpit 实际显示为准），并准备好它给你的 API 密钥。只下载本系统源码、不打开 Cockpit，是不能生图的。

## 2．下载并放好文件夹

下载源码 ZIP：https://github.com/ManonDuu/Headlight-Image-Generation-System-v2/archive/refs/heads/main.zip

双击解压，把解压后的文件夹改名为 `Headlight-Image-Generation-System-v2`，放到个人文件夹（Finder 按 `⇧⌘H` 进入）。不要放进旧版目录，也不要和旧版合并覆盖。

按 `⌘空格`，搜索「终端」打开。下面的命令块分别复制、回车；遇到报错先停下来。

## 3．安装依赖（首次一次）

已有 Homebrew 可跳过第一条；否则按 https://brew.sh/ 的说明安装。如果提示安装 Command Line Tools，就安装。输入 Mac 登录密码时屏幕上不显示字符，是正常的。

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
```

```bash
if [ -x /opt/homebrew/bin/brew ]; then eval "$(/opt/homebrew/bin/brew shellenv)"; elif [ -x /usr/local/bin/brew ]; then eval "$(/usr/local/bin/brew shellenv)"; fi
brew install python@3.12 ruby@3.3 nginx curl tesseract
```

```bash
cd "$HOME/Headlight-Image-Generation-System-v2" &&
export PATH="$(brew --prefix ruby@3.3)/bin:$(brew --prefix)/bin:$(brew --prefix)/sbin:$PATH" &&
"$(brew --prefix python@3.12)/bin/python3.12" -m venv .venv &&
source .venv/bin/activate &&
python3 -m pip install Pillow==11.3.0 &&
gem install --user-install webrick --no-document &&
chmod u+x deploy/image_probe.py deploy/ocr.py
```

检查环境：

```bash
ruby -rwebrick -e 'puts "Ruby / WEBrick OK"' &&
python3 -c 'import sys,PIL; print(sys.version); print("Pillow",PIL.__version__)' &&
nginx -v && curl --version | head -1
```

应看到 Ruby / WEBrick OK、Python 3.12 和 Pillow 11.3.0。

## 4．填写自己的连接配置

先打开 Cockpit，再运行：

```bash
cd "$HOME/Headlight-Image-Generation-System-v2" &&
source .venv/bin/activate &&
python3 scripts/setup-proxy.py &&
python3 scripts/detect-image-model.py
```

按提示填写：

- 反代 Base URL：本机 Cockpit 一般填 `http://127.0.0.1:62037/v1`
- 模型 id：以 `detect-image-model.py` 列出的实际模型为准，示例是 `gpt-image-2.6`
- API 密钥：粘贴后屏幕上完全不显示，直接回车即可

检测只读取模型列表，不会生图。以后要改配置，运行 `python3 scripts/setup-proxy.py --replace`。不要把密钥发给别人或贴进聊天。

## 5．启动和使用

每次新开终端都运行这一块：

```bash
if [ -x /opt/homebrew/bin/brew ]; then eval "$(/opt/homebrew/bin/brew shellenv)"; elif [ -x /usr/local/bin/brew ]; then eval "$(/usr/local/bin/brew shellenv)"; fi
cd "$HOME/Headlight-Image-Generation-System-v2" &&
export PATH="$(brew --prefix ruby@3.3)/bin:$(brew --prefix)/bin:$(brew --prefix)/sbin:$PATH" &&
source .venv/bin/activate &&
python3 -u scripts/run-proxy.py
```

然后在浏览器打开模块主页：http://127.0.0.1:18080/

- 01 参考图卖点重构、02 产品替换：在主页点对应卡片
- 03 整套亚马逊附图：http://127.0.0.1:18080/listing/
- 04 产品精修建模渲染：http://127.0.0.1:18080/retouch/
- 05 自由生图：http://127.0.0.1:18080/free/ （也可以在主页点第 5 张卡片「自由生图」）

第一次每个模块先试一张，会消耗真实额度。

保持 Cockpit 和这个终端窗口运行。退出时先等任务结束，在终端按 `Control+C`。下次使用重新打开 Cockpit，再运行第 5 步的启动命令。

如果只想先看看界面、不生图，可以运行 `python3 scripts/preview-ui.py`，再打开 http://127.0.0.1:18080/ 。

## 常见问题

- 页面打不开：看启动终端有没有报错，确认地址是 `http://127.0.0.1:18080/`。
- 18080 端口被占用：可能旧版或本系统已经在运行，先在原来的终端按 `Control+C` 停掉，不要重复启动。
- 提示 401：检查 Cockpit 是否启动、密钥和额度是否正确。
- 求助时不要发送密钥。
