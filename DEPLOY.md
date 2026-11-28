# GitHub 和 Render 部署

本目录包含 Render 的公开虚构演示与密码保护的在线上传工作区、本地网页上传版及完整命令行源码。线上默认拦截敏感信息；仅在资料所有人明确授权发送至 Render、DeepSeek 后，才可主动关闭拦截并确认本次授权。未经授权的真实资料使用本机处理。

## 本地试玩

```powershell
python -m pip install -r requirements.txt
python web.py
```

打开 [http://127.0.0.1:8000](http://127.0.0.1:8000)，可以上传客户资料自动分析，也可以点击 **运行虚构示例**。Windows 用户可双击 `run_local_web.cmd` 启动并自动打开浏览器。Render 公开示例使用 3 份虚构文字资料，不触发商业 OCR 费用；登录后可点击「测试 DeepSeek OCR」识别一张虚构图片。未经授权的真实客户文件仍只能在本机处理。

## 放入 GitHub

建议用一个单独的 **私有仓库**。只提交此文件夹（`customs_bond_render`）内的源码和经检查的空白模板 `assets/customs_bond_blank.pdf`，将 `render.yaml` 放在仓库根目录。空白模板不含任何已填值，已移除文档元数据；逐页比较确认保持原版排版、字段 ID 和标签。不提交客户 PDF、ZIP、输出档案、密码、个人路径或令牌。`.gitignore` 排除了其他 PDF 和客户文件。

## 部署到 Render

1. 在 [Render 控制台](https://dashboard.render.com/) 选择 **New → Blueprint**，用 GitHub 连接选择此仓库和 `main` 分支。对于私有仓库，需授权 Render 读取该仓库。
2. 确认 Render 找到仓库根目录的 `render.yaml`，预览计划显示 **Free**，再部署。不需要数据库、API 密钥或付费服务。
3. 部署完成后，在服务页面打开生成的网址，先访问 `/healthz`，再回到首页点击运行并下载 PDF。

如果选择手动创建 Web Service，设置如下：

| 选项 | 值 |
|---|---|
| Runtime | Python |
| Instance Type | Free |
| Build Command | `pip install -r requirements-web.txt && python demo_ocr.py` |
| Start Command | `gunicorn --workers 1 --threads 2 --bind 0.0.0.0:$PORT --timeout 240 web:app` |
| Health Check Path | `/healthz` |
| Environment | `PYTHON_VERSION=3.12.12`，另在 Render 设置私密变量 `DEEPSEEK_API_KEY` |

Render 不再安装自部署 OCR 的 ONNX 模型或 OpenCV。构建检查只验证商业适配器和固定 PDF 模板，不发送付费请求。在服务 Environment 点击添加变量：键 `DEEPSEEK_API_KEY`，值为你在 DeepSeek 平台取得的密钥（不要分享或提交 GitHub）；保存并部署后，登录网页点击「测试 DeepSeek OCR（1 张虚构图片）」，这会实际调用官方 OCR API，可能产生费用。普通文字 PDF 不调用商业接口。默认拦截敏感信息；关闭后仍须确认资料所有人授权向 Render 和 DeepSeek 发送。接口按页收费，具体以 [DeepSeek OCR 官方文档](https://api-docs.deepseek.com/guides/ocr/) 为准。

GitHub 仓库是私有的，并不意味着 Render 演示网址也是私有的。因此公开示例不接收上传，在线测试上传需要访问密码。Blueprint 的 `generateValue: true` 会为 `BOND_TEST_UPLOAD_PASSWORD` 自动生成随机密码。部署后在服务的 Environment 页面查看并复制密码，回网页登录（请勿公开密码）。使用服务原始 `onrender.com` HTTPS 网址；会话 20 分钟到期，单次测试工作区只允许一个会话。免费服务闲置后可能需要等待启动。若手动创建 Web Service 而非 Blueprint，须手动添加至少 16 位随机的 `BOND_TEST_UPLOAD_PASSWORD` 才会显示线上上传入口；密码应保存在 Render 的环境配置中。

新版页面始终显示「上传文件并自动分析」。如果登录按钮没有出现，上传区会明确显示配置缺失原因。可以访问服务的 `/api/capabilities`，其中 `cloud_config_status` 应为 `ready`；`password_missing` 时需要在 Environment 补充密码。`BOND_TEST_UPLOAD_ORIGIN` 只包含 HTTPS 服务地址而非秘密，设置为本项目当前的 `https://customs-bond-agent.onrender.com`。如果以后更换服务域名，同步更新这个值。不要关闭访问保护来解决配置问题。

如果网页仍是旧界面，请在 Render 的 Deploys 查看当前运行的提交，选择 Manual Deploy → Deploy latest commit；待 Live 后刷新。网页底部会显示当前部署的短提交号。登录后可点击「检查 API Key（不识别图片）」通过官方 `/models` 验证密钥，不上传文档；HTTP 401 表示认证未通过，403 表示请求被禁止，402 表示余额不足。环境变量存在并不意味着密钥有效。检查成功后再测试 OCR。

## 验证

```powershell
python -m unittest discover -s tests -v
```

测试包含首页、健康检查、禁止上传、下载响应、PDF 仍可编辑，以及 166 个字段与报告一致。
