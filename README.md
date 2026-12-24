# 车灯生图系统 2.0.0 — 五模块 Cockpit 反代版

这是 **五模块反代版（2.0.0）**：在已经验收的四个模块基础上，加入第 5 个模块「自由生图」。所有模块的生图请求都发到你自己电脑上的 Cockpit。它不是 Google 版，也不要和旧的 `Manon-Private` 主线混用。

上一版 **四模块反代版** 继续保留在 https://github.com/ManonDuu/Headlight-Image-Generation-System ，不受本版本影响。

本版本发布在公开仓库 https://github.com/ManonDuu/Headlight-Image-Generation-System-v2 。

Mac 同事安装步骤见 [INSTALL.zh-CN.md](INSTALL.zh-CN.md)。详细行为和配置字段见 [docs/PROXY.md](docs/PROXY.md)，自由生图说明见 [free-gen/README.md](free-gen/README.md)。

本目录是干净的发布副本，不带 Git 历史。已去掉真实密钥、真实配置、用户图片、对话数据和运行日志。规则、提示词、页面、测试、启动脚本和无密钥模板都保留。

## 五个模块和入口

统一入口是 `http://127.0.0.1:18080/`（模块选择页）。

| 模块 | 入口 |
|---|---|
| 模块选择页（首页） | http://127.0.0.1:18080/ |
| 01 参考图卖点重构 | http://127.0.0.1:18080/ （首页卡片 01） |
| 02 产品替换 | http://127.0.0.1:18080/ （首页卡片 02） |
| 03 整套亚马逊附图 | http://127.0.0.1:18080/listing/ |
| 04 产品精修建模渲染 | http://127.0.0.1:18080/retouch/ |
| 05 自由生图 | http://127.0.0.1:18080/free/ |

首页第 5 张卡片「自由生图」进入 `/free/`。

## 自由生图（05）这次包含的能力

- ChatGPT 风格对话界面：项目分组、最近对话、搜索、重命名、分页加载。
- 可附多张参考图，不再限制 4 张；支持 PNG、JPEG、WebP 等常见格式。
- 比例默认「跟随原图」，也可选常用比例或自定义 `W:H`。
- 多轮对话自动带上前面的文字要求；可延续上一张成图，也可引用历史里的任意图片。
- 局部涂抹：画笔、橡皮擦、撤销；发送时附带「原图 + 高亮标注图」引导只改涂抹区域。
- 点击图片可全屏查看；支持重新生成、复制提示词、编辑重发。

## 哪些环境已经验证

- macOS：用户已在自己的 Mac 上测试并验收自由生图模块和整套五模块入口。
- Linux：本发布目录的离线测试在 Linux 上通过（见 `RELEASE.json`）。
- Windows：当前没有做安装或运行验证，不能保证这些命令能直接运行。

## 每人使用自己的 Cockpit

每台电脑都要用自己的 Cockpit，并用自己的 ChatGPT 账号登录、配置自己的 API 密钥。`127.0.0.1` 和 `localhost` 只指向正在操作的那一台电脑，不能把你的本机地址交给另一台电脑共用。

配置不写在网页里。`python3 scripts/setup-proxy.py` 用隐藏输入读取密钥，密钥不会出现在命令参数或页面上。`secrets/` 只留在本机，不要上传、不要提交、不要放进聊天。

## 两种启动方式

准备模式不需要密钥，也不会生图。01/02 使用原来的模拟模式，03/04/05 页面能打开，但生成保持未连接。

```sh
python3 -m pip install Pillow==11.3.0
python3 scripts/preview-ui.py
```

浏览器打开它打印的 `http://127.0.0.1:18080`。这一步需要本机有 Python 3、Ruby 和 Pillow。不需要 nginx。

真实模式才会连接你本机的 Cockpit：

```sh
python3 scripts/setup-proxy.py
python3 scripts/detect-image-model.py
python3 scripts/run-proxy.py
```

浏览器打开 `http://127.0.0.1:18080/`。真实模式还需要 PATH 里有 `nginx`、`ruby` 和 `curl`。它只监听本机 18080，不监听公网，并会一并启动自由生图（内部端口 8777）。`baseUrl` 在本机 Cockpit 上使用 `http://127.0.0.1:62037/v1`。

## 页面和失败后的操作

01–04 模块左上角的 PictureOps 品牌区会回到模块选择页 `http://127.0.0.1:18080/`。

自动重试是 0 次。某张图失败后，由人在页面上再次提交；系统不会自己补发。

`deploy/budget.json` 里的金额是本系统记账用的保守预留，不是 Cockpit 或供应商账单。失败、超时和中断不会自动退还这笔预留。

## 不要上传的内容

不要上传 `secrets/`、真实 `.env`、真实 `image-proxy.json`、用户图片、自由生图对话数据（`free-gen/data/`）、任务数据库、用量日志或其他运行数据。仓库里的 `deploy/image-proxy.example.json` 和 `.env.example` 只是空模板。
