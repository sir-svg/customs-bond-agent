# GitHub 和 Render 部署

本目录包含可公开演示的 Render 网页、本地网页上传版和完整的本地命令行源码。**Render 网页只使用虚构资料，真实文件必须在本地网页或命令行处理。**

## 本地试玩

```powershell
python -m pip install -r requirements.txt
python web.py
```

打开 [http://127.0.0.1:8000](http://127.0.0.1:8000)，可以上传客户资料自动分析，也可以点击 **运行虚构示例**。Windows 用户可双击 `run_local_web.cmd` 启动并自动打开浏览器。部署版处理 3 份虚构的文字资料及 1 张程序生成的虚构图片，使用本地于服务器的 RapidOCR/ONNX 模型进行真实 OCR，填入 b008 后生成 11 页可编辑 PDF。真实客户文件仍然只在你的电脑本机处理。

## 放入 GitHub

建议用一个单独的 **私有仓库**。只提交此文件夹（`customs_bond_render`）内的源码，将 `render.yaml` 放在仓库根目录。不提交真实 PDF、ZIP、输出档案、密码、个人路径或令牌。`.gitignore` 为此排除了这些文件；如果以后加入新示例，仍需在提交前确认数据是虚构的。

## 部署到 Render

1. 在 [Render 控制台](https://dashboard.render.com/) 选择 **New → Blueprint**，用 GitHub 连接选择此仓库和 `main` 分支。对于私有仓库，需授权 Render 读取该仓库。
2. 确认 Render 找到仓库根目录的 `render.yaml`，预览计划显示 **Free**，再部署。不需要数据库、API 密钥或付费服务。
3. 部署完成后，在服务页面打开生成的网址，先访问 `/healthz`，再回到首页点击运行并下载 PDF。

如果选择手动创建 Web Service，设置如下：

| 选项 | 值 |
|---|---|
| Runtime | Python |
| Instance Type | Free |
| Build Command | `pip install -r requirements-web.txt && pip install --no-deps -r requirements-ocr-engine.txt && python demo_ocr.py` |
| Start Command | `gunicorn --workers 1 --threads 2 --bind 0.0.0.0:$PORT --timeout 120 web:app` |
| Health Check Path | `/healthz` |
| Environment | `PYTHON_VERSION=3.12.12`, `OMP_NUM_THREADS=1`, `OPENBLAS_NUM_THREADS=1` |

OCR 模型权重随 `rapidocr-onnxruntime==1.4.4` 安装包提供，构建时 `demo_ocr.py` 会真正运行一次 OCR、识别虚构图片并校验字段 b008。先单独安装兼容的 `opencv-python-headless` 作为服务器专用版本，再用 `--no-deps` 安装 OCR 包，避免两个 OpenCV 包冲突；其余依赖已列入 requirements-web.txt。部署完成后点「运行虚构示例」可看到 OCR 原图下载和图片字段来源。免费实例的实际耗时和内存仍需在 Render 上验证；不要为了演示自动升级付费实例。

GitHub 仓库是私有的，并不意味着 Render 演示网址也是私有的。这个演示网址可公开访问，所以不会接受真实资料。免费服务闲置后可能需要等待启动。

## 验证

```powershell
python -m unittest discover -s tests -v
```

测试包含首页、健康检查、禁止上传、下载响应、PDF 仍可编辑，以及 166 个字段与报告一致。
