# 自由生图（模块 05）

对话式自由生成 / 改图模块。独立服务端口 **8777**，网关路径 **/free/**。

## 能力

- ChatGPT 式界面：左侧历史、中间消息、底部输入
- 无图：\`/images/generations\`
- 有图或继续改上一张：\`/images/edits\`
- 比例：复用 \`secrets/image-proxy.json\` / example 中的 sizes（含 1:1、3:4、4:3、9:16、16:9、2:3、3:2 等）
- 涂抹蒙版：由本模块自建 multipart，附加 OpenAI 风格 \`mask\` 字段（透明=编辑区）。**未修改**共享 \`deploy/image_proxy.py\`，原 01–04 转发不变
- 离线预览 \`--preview\`：页面可开，明确拒绝假装生成
- 失败不自动重试

## 启动

离线预览（整站）：

\`\`\`bash
python3 scripts/preview-ui.py
# http://127.0.0.1:18080/  与  /free/
\`\`\`

真实反代：\`python3 scripts/run-proxy.py\`（会一并拉起 free-gen）

## 数据

对话与图片保存在本模块 \`--data\` 目录（预览默认 \`preview-data/free\`）。
