# PDF 转 Markdown 替代方案可行性

> 2026-11-17 · 本机验证。目标：一本超过 300 页的 PDF 一次提交、一份 Markdown，离线运行，不依赖 MinerU。以下结论来自本机测试和官方源码，尚未集成进产品 EXE。

**决定：有可用文字层时直接提取，扫描页用 RapidOCR CPU。** 小米在《孟子》同样本上约为 RapidOCR CPU 耗时的 41 倍，超过用户给出的 10 倍上限，已退出项目方案。局部重识别在已知问题行上实测约 0.02 至 0.34 秒。[小米两页对照](孟子小米OCR对照实测.md) · [局部重识别与 RAG 评估](OCR修补与RAG质量评估.md)

| 用户关心的问题 | 当前结论 |
| --- | --- |
| 超过 300 页能否一次转完？ | 可以。321 页混合文档和 321 页全扫描文档各一次提交给本地探针，两者都写成了含 321 页的单份 Markdown。 |
| 本机 CPU 能否做扫描 OCR？ | 可以。RapidOCR 的 321 张合成扫描页转换用时 309.6 秒，预设文字 321/321 命中；另抽了 6 张真实扫描页，中位约 2.10 秒/页。 |
| 小米 CPU 能否实际跑模型？ | 可以。哈希一致的官方权重，4 张合成扫描页已识别。3 张简单页中位 18.9 秒；复杂页 24.8 秒并输出可识别的两块文本、表格及公式。 |
| 小米 GPU 曾验证到哪一步？ | Windows NVIDIA 驱动的实际 CUDA 核函数通过；小米 GPU 推理未测试。该路线已退出项目方案。 |

## MinerU 的 300 页是哪一层

用户当前入口确实遇到 300 页限制。上次查到桌面版常规 PDF 路径提交给远端服务；本轮在同一安装包中没有用常见页数配置或文案匹配到固定的 300，未运行桌面端，也未验证该账号或当前服务端的配置，不能确定 300 具体出自哪一层。[原调研的桌面调用链](本机格式转换工具调研.md#pdf--markdownmineru)；[当前公开 API 说明](https://mineru.net/doc/docs/index_en/)分别列标准 600 页、轻量 20 页，不能套用到你的桌面入口。

同目录的 MinerU Python 3.4.4 与桌面版是两条链：[本地 CLI 的结束页函数](<F:/MinerU/mineru/utils/pdf_page_id.py:5>)在未指定页码时取文档末页；[Gradio 参数](<F:/MinerU/mineru/cli/gradio_app.py:1510>)默认上限 1000，可配置；[pipeline](<F:/MinerU/mineru/backend/pipeline/pipeline_analyze.py:207>)按窗口调度，64 是窗口默认值。没有运行 MinerU 做超过 300 页的实测。**重建的收益是移除服务端与旧工具依赖、控制分流和整本输出；不能从 300 页现象推出 MinerU 本地引擎本身必须重写。**

## 本机硬件与运行时

- Windows 11 x64；i9-13980HX，24 核 / 32 线程；系统可见内存 63.6 GiB，首次检测时约 36.6 GiB 可用。项目所在 E: 当时约 203 GiB 空余。
- GeForce RTX 4060 Laptop GPU，计算能力 8.9，驱动 566.07；`nvidia-smi` 报 8188 MiB 总显存、当时 6995 MiB 可用。驱动报告的 CUDA 版本是 12.7，本机已装的 Toolkit 是 12.3，应用用的预编译 CUDA 包是另一件事。
- 主 Python 3.13.9 与 MinerU 自带 Python 3.12.13 均为 PyTorch 2.13.0+cpu，CPU 矩阵乘法成功，`torch.cuda.is_available()` 都为 False；不是显卡坏了，也不能从 Toolkit 已安装推出 Python 具备 GPU 支持。主环境 Transformers 5.6.2 的 Qwen3.5 小型图文模型 CPU 前向也通过，随后以真实权重完成下表测试。
- [CUDA 验证脚本](<E:/AI_dev_11/Format conv/验证/PDF转Markdown/cuda_probe.py>)用已安装的 NVRTC 12.3 即时编译本地探针，经 NVIDIA 驱动启动 GPU 核函数，读回 32 个正确结果；创建上下文后可用约 7099 MiB。最初 `nvcc` 在 PATH 找不到 MSVC `cl.exe`，因此改用无需主机编译器的 NVRTC。该结果只验证 CUDA 计算链，不能代表 OCR 模型在 8 GiB 中一定能跑。
- 官方 BF16 权重约 1.63 GiB；GPU FP16 的权重仅是总开销一部分，图像预填充、上下文、KV 缓存、CUDA 运行库和 Windows 桌面占用都会影响实际峰值。以单页、并发 1 起步，避免从文件大小推导吞吐或保证不会 OOM。

## 本机实测

除下载官方权重和验证包外，下面各 OCR 测试只使用本机文件。模型以本地路径载入，禁用远程代码，显式使用本地 ONNX 权重，探针拦截 Python socket 的解析与连接调用，三类 OCR 实测均无被拦截的调用；本机未做系统级断网或全进程网络抓包。原四处工具及原文档没有改动。

| 验证 | 实际输出与指标 | 能说明什么 |
| --- | --- | --- |
| PyMuPDF 文字层，既有 330 页 PDF | 原样读取，329 页有文字，第 299–302 页和末页均可取，3.0 秒。数据见[混合探针记录](<E:/AI_dev_11/Format conv/验证/PDF转Markdown/run-321-retest/metrics.json>)。 | 文字层可以不经过 OCR；这不是 330 页完整版面或 Markdown 质量验证。 |
| PyMuPDF + RapidOCR，321 页混合 PDF | 309 页直接提取、12 页 OCR，包含第 299、300、301、321 页扫描；一次输出按序 321 页，12/12 命中预设页号和中文。转换 11.915 秒，输入哈希未变。见[Markdown](<E:/AI_dev_11/Format conv/验证/PDF转Markdown/run-321-retest/mixed_321.md>)。 | 一次任务可跨 300 页，只识别需要 OCR 的页面。 |
| PyMuPDF + RapidOCR，321 页全扫描 PDF | 321 页均无文字层，321/321 命中预设文本，一份连续 Markdown，转换 309.551 秒（不含生成合成 PDF），页耗时中位 0.960 秒、P95 0.997 秒。含生成合成样本的进程峰值约 2.06 GiB，输入哈希未变。见[Markdown](<E:/AI_dev_11/Format conv/验证/PDF转Markdown/run-321-all-scan/mixed_321.md>)和[指标](<E:/AI_dev_11/Format conv/验证/PDF转Markdown/run-321-all-scan/metrics.json>)。 | 全扫描文档也可超过 300 页。合成页只有简单文字，不代表排版或真实书籍速度。 |
| RapidOCR，真实扫描 PDF 抽样 | 从 199 页扫描件只读抽 6 页，150 DPI；6/6 得到非空文字，中位 2.095 秒/页，范围 1.275–2.472 秒。有些页面包含更复杂行布局，没有对照转录稿，未计算准确率。见[仅指标的记录](<E:/AI_dev_11/Format conv/验证/PDF转Markdown/real-scan-sample-metrics.json>)。 | 真实扫描页较简单合成页慢；数字不用于承诺整书耗时。 |
| Xiaomi-OCR-0 官方权重，CPU FP32 | PyTorch 2.13.0+cpu、TorchVision 0.28.0+cpu、Transformers 5.6.2，8 个 Torch 线程。权重载入 2.934 秒，测试进程峰值约 5.46 GiB。3 张相同类型、1240×1755 的简单扫描页全部命中，耗时 18.763–18.918 秒，均生成 17 tokens；另 1 张合成版面 24.814 秒，两个块顺序、表格结构和公式内容均命中。没有测真实书的表格准确率、图片保留或跨页合并。见[CPU 指标](<E:/AI_dev_11/Format conv/验证/PDF转Markdown/xiaomi-cpu-metrics.json>)。 | 不是参数推算，是真实权重 CPU 推理；即使简单页也约为 CPU 快速模式的 20 倍耗时，不宜做整书默认。仅作量级：若 321 页都与本次简单页相当，18.9 秒 × 321 约 101 分钟，**不是整书实测或承诺**。 |

### 下载与复现证据

- 本机直连 Hugging Face 权重地址约 6 秒连接超时；改用 Xiaomi README 列出的官方 ModelScope 镜像，64 MiB 区间在约 2 秒内返回，完整权重分段取回。本地文件 SHA-256 为 `d4551e9f6127ac9e35cff7b4f7a72a90410e03e6c8676a36f0e2b7eaeb5d5348`，与 [Hugging Face 官方权重页](https://huggingface.co/xiaomi-research/Xiaomi-OCR-0/blob/main/model.safetensors)完全一致。
- NVIDIA 驱动可匹配 [Windows PyTorch 2.14.0 cu126](https://pytorch.org/get-started/previous-versions/#v2140)；TorchVision CUDA wheel 下载且哈希通过。PyTorch wheel 全长 2,602,775,157 字节，两个官方端点都出现分段超时；有分段一次重试后仍失败，最后停止在约 438 MiB 片段，未拼接、加载或安装该 wheel。没有用 CPU 结果代报 GPU 结果，也无需因此更新驱动。若继续，优先使用可靠网络或手工准备同版官方包后验 SHA-256，再跑本地同样本。
- 在当前项目 PowerShell 中可复跑：`& 'F:\python313\python.exe' -I -B -S '验证\PDF转Markdown\pdf_stream_probe.py' '验证\PDF转Markdown\run-new' --all-scan`（输出目录必须新建）；`& 'F:\python313\python.exe' -I -B -S '验证\PDF转Markdown\xiaomi_model_probe.py' cpu xiaomi-cpu-retest.json --complex`（输出名必须未使用）。脚本、模型、验证包与所有产物均位于当前项目，未安装到系统或原有环境。

## 上游实现核查

核查日期：2026-11-17。证据来自 Xiaomi-OCR-0 [代码提交 `4abc240`](https://github.com/xiaomi-research/Xiaomi-OCR-0/commit/4abc240285b69a2965cf64762101ddb4ab35f32d)、[官方模型版本 `bbd8cf8`](https://huggingface.co/xiaomi-research/Xiaomi-OCR-0/commit/bbd8cf8d21f256b3644b44cb860f3a7cecb93c30) 和 Any2Markdown [代码提交 `54bf7f0`](https://github.com/SeerRay-Lab/Any2Markdown/commit/54bf7f0a27d87ef43b712b948c97ec23bfa81c59)。本节仅说明上游实现和公开资料；当前本机的权重校验、兼容性和耗时实测见上节。

### Xiaomi-OCR-0：模型、输入及长 PDF

- 小米将其描述为基于 Qwen3.5-0.8B 的视觉语言模型，推理架构为 `Qwen3_5ForConditionalGeneration`。代码和官方模型均为 Apache-2.0。官方 BF16 权重只有一个 `model.safetensors`，文件大小 **1,746,937,856 字节（1.75 GB / 1.63 GiB）**；本地载入还要保留 `config.json`、`processor_config.json`、`tokenizer.json`、`tokenizer_config.json` 和 `chat_template.jinja`。以上六个文件约 1.77 GB（1.65 GiB）；示例、报告和评测资产不是推理必需文件。磁盘体积不能当作运行峰值显存。[代码许可证](https://github.com/xiaomi-research/Xiaomi-OCR-0/blob/4abc240285b69a2965cf64762101ddb4ab35f32d/LICENSE) · [模型文件清单](https://huggingface.co/xiaomi-research/Xiaomi-OCR-0/tree/main) · [模型元数据（精确字节）](https://huggingface.co/api/models/xiaomi-research/Xiaomi-OCR-0?blobs=true)
- 模型的文档解析输入是**单张页面或区域图像**，PDF 是封装层拆页处理。整页输出是按阅读顺序生成的 Markdown，公式用 LaTeX，表格先生成 OTSL，由上游后处理转为 Markdown 内嵌 HTML。默认提示词忽略页眉页脚；跨页条目、跨页表格、原图提取和导出不能由单页 OCR 自动保证。小米公布的三个文档解析成绩（95.24 / 96.83 / 87.94）来自两阶段区域方法，不能直接拿来估计整页模式结果或本机速度。[小米 README](https://github.com/xiaomi-research/Xiaomi-OCR-0/blob/4abc240285b69a2965cf64762101ddb4ab35f32d/README.md) · [评测入口](https://github.com/xiaomi-research/Xiaomi-OCR-0/blob/4abc240285b69a2965cf64762101ddb4ab35f32d/evaluation_pipeline/README.md)
- 模型图像处理器按面积把输入约束在 `65,536–16,777,216` 像素并对齐 32 像素网格；配置字段名 `longest_edge` 在这里表示面积上限，单位并非边长。小米 Demo/MCP 的 PDF 先用 PDFium 以 **150 DPI** 栅格化，图像宽度超过 **2200 px** 时缩小；进入共享 OCR 前再按比例缩至最长边不超过 **2048 px**。A4 竖版 150 DPI 约为 1240 × 1754 像素。上述是处理默认值，分辨率应结合小字和公式验证，不能靠一味提高 DPI 绕过下游缩放。[图像处理器配置](https://huggingface.co/xiaomi-research/Xiaomi-OCR-0/blob/main/processor_config.json) · [缩放代码](https://github.com/xiaomi-research/Xiaomi-OCR-0/blob/4abc240285b69a2965cf64762101ddb4ab35f32d/evaluation_pipeline/cropping.py#L5-L12) · [PDF 渲染代码](https://github.com/xiaomi-research/Xiaomi-OCR-0/blob/4abc240285b69a2965cf64762101ddb4ab35f32d/skills/xiaomi-ocr/mcp_ocr_server.py#L354-L406) · [Ollama 对齐预处理](https://github.com/xiaomi-research/Xiaomi-OCR-0/blob/4abc240285b69a2965cf64762101ddb4ab35f32d/pipeline/ollama_backend.py#L20-L39)
- MCP `ocr_pdf` 默认 `max_pages=None`，表示处理全部页面，显式正数只取前 N 页；浏览器界面也默认提交整份 PDF。Demo API 如显式传 `max_pages`，只接受 1–10,000，此值是请求字段约束；**80 MiB 是 Demo 的请求体上限**，Base64 加 JSON 意味着原 PDF 能上传的大小略低于 60 MiB，和模型上下文不同。默认输出预算 **4096 tokens/页（区域模式为每区域）**；SGLang/vLLM 的文档示例为 16,384 总上下文，Ollama 专用传输默认 32,768，图片与提示词也占用上下文。页数上限和输出 token 上限不能互相换算。[Demo 参数及上传代码](https://github.com/xiaomi-research/Xiaomi-OCR-0/blob/4abc240285b69a2965cf64762101ddb4ab35f32d/demo/server.py) · [浏览器提交参数](https://github.com/xiaomi-research/Xiaomi-OCR-0/blob/4abc240285b69a2965cf64762101ddb4ab35f32d/demo/static/app.js#L977-L981) · [MCP 实现](https://github.com/xiaomi-research/Xiaomi-OCR-0/blob/4abc240285b69a2965cf64762101ddb4ab35f32d/skills/xiaomi-ocr/mcp_ocr_server.py#L397-L447) · [Ollama 传输](https://github.com/xiaomi-research/Xiaomi-OCR-0/blob/4abc240285b69a2965cf64762101ddb4ab35f32d/pipeline/ollama_backend.py#L52-L69)
- 小米 Demo/MCP 当前会先读入整个 PDF，逐页栅格化并把待识别 PNG 放入列表，再发起 OCR；Demo 的预览回调同时落盘副本。逐页显示进度、并发识别和按页顺序拼装均已实现，但渲染和 OCR 没有交叠，也没有只保留固定数量页面的工作队列。长 PDF 桌面实现可复用 PDFium 和后处理，另做逐页或小批渲染、识别、释放和有序写出。[PDF 生命周期](https://github.com/xiaomi-research/Xiaomi-OCR-0/blob/4abc240285b69a2965cf64762101ddb4ab35f32d/skills/xiaomi-ocr/mcp_ocr_server.py#L354-L447) · [预览回调](https://github.com/xiaomi-research/Xiaomi-OCR-0/blob/4abc240285b69a2965cf64762101ddb4ab35f32d/demo/server.py#L169-L205)
- `page` 整页模式只需要模型、Pillow 和 pypdfium2。`region` 模式另需兼容的 PaddlePaddle、`paddlex[cv]`、Shapely 和 PP-DocLayoutV3 权重，首次使用可能下载版面模型，可设 `XIAOMI_OCR_LAYOUT_DEVICE=cpu` 将版面与 OCR 的计算设备分开。官方建议普通印刷排版用区域；手写、书法、异形排版优先整页，区域切分可能丢上下文。[基础依赖](https://github.com/xiaomi-research/Xiaomi-OCR-0/blob/4abc240285b69a2965cf64762101ddb4ab35f32d/requirements.txt) · [区域依赖](https://github.com/xiaomi-research/Xiaomi-OCR-0/blob/4abc240285b69a2965cf64762101ddb4ab35f32d/requirements-paddlex.txt) · [小米 Demo 说明](https://github.com/xiaomi-research/Xiaomi-OCR-0/blob/4abc240285b69a2965cf64762101ddb4ab35f32d/demo/README.md)

### Windows 本地推理路径

| 路径 | 在 RTX 4060 Laptop / 驱动 566.07 上的证据与边界 |
| --- | --- |
| **Transformers + 官方权重** | 优先验证。小米模型卡提供 Python 3.13、`transformers==5.17.0`、`torch==2.14.0`、`torchvision==0.29.0` 的整页示例，用 `AutoProcessor` 与 `AutoModelForImageTextToText`，CUDA 推理使用 FP16。显式选择 PyTorch 官方 Windows `cu126` wheel；CUDA 12.6 Update 3 对应 Windows 驱动 561.17，低于 566.07，预编译 wheel 不需要重编现有 CUDA Toolkit 12.3。避开 CUDA 13 构建，NVIDIA 文档要求 R580 或更新驱动。可用本地模型目录和页面图像直接调用，不需要启动服务。该组合的单页推理和实际峰值还要在本机测量，CPU wheel 可做独立功能对照。[小米模型卡](https://huggingface.co/xiaomi-research/Xiaomi-OCR-0/blob/main/README.md#transformers) · [PyTorch Windows `cu126`](https://pytorch.org/get-started/previous-versions/#v2140) · [NVIDIA CUDA 12.6 驱动表](https://docs.nvidia.com/cuda/archive/12.6.3/cuda-toolkit-release-notes/index.html#cuda-driver) · [CUDA 版本兼容](https://docs.nvidia.com/deploy/cuda-compatibility/latest/minor-version-compatibility.html) |
| **Ollama + 社区 BF16 GGUF** | Ollama 有 Windows 原生版本；其 Windows 文档 NVIDIA 门槛为 551.61，通过驱动号初筛，仍须实测实际 GPU 卸载。小米提供接入文档，社区包 `longwayxu/xiaomi-ocr-0:bf16`（清单前缀 `e66e0eaee51a`）约 1.8 GB，内含 773M 语言模型和 101M 视觉投影。使用小米的专用 loopback 传输，保留其非思考提示词、图像预处理及解码设置；只拉取模型不能复现这些设置。小米记录的是 Ollama 0.35.0 的 Apple Silicon 对齐和 Linux 单页烟测，还观察到公式差异；不能据此保证发布包、Windows 或长 PDF 的精度与速度。[Ollama Windows](https://docs.ollama.com/windows) · [模型发布清单](https://ollama.com/longwayxu/xiaomi-ocr-0:bf16) · [小米实验说明](https://github.com/xiaomi-research/Xiaomi-OCR-0/blob/4abc240285b69a2965cf64762101ddb4ab35f32d/OLLAMA.md) |
| **llama.cpp + 社区 GGUF** | llama.cpp 发布 Windows x64 的 CUDA 12.4、Vulkan 和 CPU 构建；社区转换要同时提供语言 GGUF 和匹配的 `mmproj` 才能识别图像。小米模型卡列出社区转换，但不确认量化后识别精度，适合作为体积和分发候选，后续与官方权重同页比较。[llama.cpp 发布](https://github.com/ggml-org/llama.cpp/releases) · [转换作者的实测与文件说明](https://github.com/xzl01/Xiaomi-OCR-0-GGUF#quick-start) · [小米模型卡](https://huggingface.co/xiaomi-research/Xiaomi-OCR-0/blob/main/README.md#community-model-conversions) |
| **vLLM / SGLang + 官方权重** | 小米 README 的推荐服务端方式。vLLM 官方不支持原生 Windows，Windows 需 WSL/Linux 或社区分支；官方指南列当前默认 CUDA 12.9、另有 12.8 和 13.2 构建。SGLang 的 NVIDIA 标准安装以 Linux 为目标，当前官方默认容器是 CUDA 13，`v0.5.19-cu129` 是其最后的 CUDA 12 容器；将 Linux 路径放到 WSL 仍需验证 GPU 透传及各自的 CUDA/PyTorch/内核组合。566.07 不满足 CUDA 13 驱动要求；CUDA 12 的次版本兼容有新特性/PTX 限制，不能凭本机装了 CUDA 12.3 就断言服务能跑。两条路径适合已具备 Linux 推理环境时再评估。[vLLM 官方安装](https://docs.vllm.ai/en/latest/getting_started/installation/gpu/) · [SGLang 官方安装](https://docs.sglang.io/docs/get-started/install) · [NVIDIA 兼容说明](https://docs.nvidia.com/deploy/cuda-compatibility/latest/minor-version-compatibility.html) |

### Any2Markdown：可借鉴，暂不直接集成

- 确切项目为 [SeerRay-Lab/Any2Markdown](https://github.com/SeerRay-Lab/Any2Markdown)（小米 README 指向的项目）。版本 0.1.0，Python 3.10+，AGPL-3.0-only；PDF 渲染用 PyMuPDF，带文本层的直接解析用 pymupdf4llm，OCR 通过 OpenAI 兼容 API。还默认安装 Office、HTTP、网页抓取等依赖；只转换 PDF 不需要 LibreOffice 和 Playwright 的 Chromium 下载步骤。小米 OCR 模型的 Apache-2.0 不覆盖 Any2Markdown 代码和其依赖的许可证。[项目元数据及依赖](https://github.com/SeerRay-Lab/Any2Markdown/blob/54bf7f0a27d87ef43b712b948c97ec23bfa81c59/pyproject.toml#L7-L35) · [安装说明](https://github.com/SeerRay-Lab/Any2Markdown/blob/54bf7f0a27d87ef43b712b948c97ec23bfa81c59/README.md)
- **默认走本机** `http://localhost:8000/v1` 的 `xiaomi-ocr-0`，它不自带或启动推理服务器；配置远端 URL 才会把需 OCR 的页面传到远端。配置文件默认 `auto`，含可用文本层的页面直接解析，混合 PDF 只 OCR 无可用文本层的页面；Web 默认 `ocr`，逐页送模型。`direct` 不调用模型，无法恢复图片中的文字或公式。Web 服务的监听默认是 `0.0.0.0:8088`，若本地对照试用则绑定回环地址。[默认配置](https://github.com/SeerRay-Lab/Any2Markdown/blob/54bf7f0a27d87ef43b712b948c97ec23bfa81c59/any2md.yaml#L7-L48) · [转换模式和模型 API](https://github.com/SeerRay-Lab/Any2Markdown/blob/54bf7f0a27d87ef43b712b948c97ec23bfa81c59/README.md)
- 默认 **200 DPI、4 个 OCR 并发、100 MiB HTTP 上传上限**。`max_image_size=4096` 传给独立图片渲染器，未传给 PDF 渲染器。PDF 没查到整体页数硬限制，但先把选中页全部写成临时 PNG、收集页面清单，再启动 OCR；HTTP 的 SSE 流传输的是分阶段状态与逐页结果，没有限制待处理图片的总数。因此可作为同样本对照和混合 PDF 分流设计参考；集成现有桌面程序宜复用小米 Apache-2.0 的后处理，沿用本地 PDF 渲染并保留页级流式处理和回收能力。[PDF 渲染](https://github.com/SeerRay-Lab/Any2Markdown/blob/54bf7f0a27d87ef43b712b948c97ec23bfa81c59/any2markdown/renderer/pdf.py#L12-L54) · [流式转换实现](https://github.com/SeerRay-Lab/Any2Markdown/blob/54bf7f0a27d87ef43b712b948c97ec23bfa81c59/any2markdown/converter.py#L310-L375) · [上传限制](https://github.com/SeerRay-Lab/Any2Markdown/blob/54bf7f0a27d87ef43b712b948c97ec23bfa81c59/any2markdown/server.py#L564-L598)

## PaddleOCR 与 RapidOCR 同页复核

2026-11-17。当前 Python 3.13 环境装有 PaddleOCR 3.7.0、PaddlePaddle 3.3.1 CPU 版、PaddleX 3.7.1，缓存有 PP-OCRv6 medium 的检测和识别权重。RapidOCR 3.9.2 使用 ONNX Runtime 1.27.0，加载 PP-OCRv6 small 检测和识别权重。这里同时比较了**模型档位和运行方式**，并非同一模型的纯运行时对比。[RapidOCR 权重来源](https://rapidai.github.io/RapidOCRDocs/latest/en/model_licenses/)及 [PP-OCRv6 技术说明](https://github.com/PaddlePaddle/PaddleOCR/blob/main/docs/version3.x/algorithm/PP-OCRv6/PP-OCRv6.en.md)有各档位和后端资料。

| 同页验证 | RapidOCR / PP-OCRv6 small / ONNX CPU | PaddleOCR / PP-OCRv6 medium / Paddle CPU |
| --- | ---: | ---: |
| 默认 oneDNN | 不适用 | 首次检测推理报 `ConvertPirAttribute2RuntimeAttribute`；关闭后通过 |
| 2 页简单中文扫描页 | 均无字符编辑错误；0.87–0.89 秒/页 | 均无字符编辑错误；15.09–15.17 秒/页 |
| 4 页合成文字（常规、小字、淡印模糊、轻微倾斜） | 共 3 次字符编辑／1,172 个参考字符 | 共 5 次字符编辑／1,172 个参考字符 |
| 6 页真实扫描书 | 6/6 有输出；中位 1.97 秒/页 | 6/6 有输出；中位 35.80 秒/页 |
| 本机检测＋识别模型文件 | 约 29.7 MiB | 约 132.7 MiB |

两边读同一页像素，PDF 栅格化为 150 DPI；各配置 4 个推理线程、单页串行，关闭方向增强，计时为预热后的 OCR 调用，不含 PDF 渲染。字符编辑数以合成参考文本为准，做 Unicode NFKC 归一化并忽略空白；6 页真实样本没有人工校对稿，不用识别字符数判断精度。PaddleOCR 关闭 oneDNN 的结果只代表**本机当前 CPU 组合**，不代表 GPU 或其他后端速度。两边显式使用已存在的本地权重，没有下载或上传。原始指标：[RapidOCR](<E:/AI_dev_11/Format conv/验证/PDF转Markdown/run-ocr-ab/rapid.json>)、[PaddleOCR](<E:/AI_dev_11/Format conv/验证/PDF转Markdown/run-ocr-ab/paddle.json>)；[复测脚本](<E:/AI_dev_11/Format conv/验证/PDF转Markdown/ocr_ab_probe.py>)，从项目根目录用 Python 3.13.9 以 `-I -B -S` 运行，分别传入 `rapid`、`paddle`、`paddle-default`（第三种用于验证默认选项的失败；重跑成功用例前需避免覆盖已有指标）。

**结论：保留 RapidOCR small 作为长文档的 CPU 默认。** 后续可用真实标注样本比较局部识别的模型档位和误改率。复杂多栏、表格和公式需另做版面解析评估，例如 [PP-StructureV3](https://paddlepaddle.github.io/PaddleOCR/main/en/version3.x/pipeline_usage/PP-StructureV3.html)。[两页局部复核实测](OCR修补与RAG质量评估.md)

## 桌面 GUI 选型复核

| 需求 | Tkinter | PySide6 Qt Widgets |
| --- | --- | --- |
| 简单文件转换 | `ttk` 足够；旧两套 Tkinter 界面和打包都已工作，通常更小、上手更快。 | 增加 Qt 本地库与插件，单窗口简单表单的收益有限。 |
| 拖放与多任务表 | 现有 [MD2PDF](<E:/AI_dev/MD2PDF/md2pdf/gui.py:19>)用 `tkinterdnd2` 和 `ttk.Treeview`，可以实现。 | 原生 Qt 拖放 API；可沿用 [EPUB2PDF 拖放组件做法](<E:/pdfconvert/src/epub2pdf/ui/drop_zone.py:14>)。表格可用 [Qt 表格组件](https://doc.qt.io/qtforpython-6/PySide6/QtWidgets/QTableView.html)独立管理选中任务、状态更新和显示。 |
| 进度、日志与取消 | [MD2PDF 用后台线程、队列和 `after` 轮询](<E:/AI_dev/MD2PDF/md2pdf/gui.py:685>)。Tkinter 也可以用 `subprocess`，需要自行把进程输出和退出事件接回界面。 | [QProcess](https://doc.qt.io/qtforpython-6/PySide6/QtCore/QProcess.html)可直接通过信号读取输出、错误和退出事件。两者都要把重活移出 UI 线程，取消子进程树也都需要另行实现。 |
| 缩放和发布 | [MD2PDF 现有 DPI 适配](<E:/AI_dev/MD2PDF/md2pdf/gui.py:64>)可复用；Tkinter 界面发布通常更轻。 | [Qt Widgets 自动处理显示缩放](https://doc.qt.io/qtforpython-6/overviews/qtdoc-highdpi.html)，仍需检查 Windows 实际缩放效果。分发时要核对 Qt 插件、版本和许可。 |

统一工具同时要显示四条转换路径、批量任务状态、进度和失败重试；PySide6 的实际收益是拖放、任务列表和子进程事件更容易接起来，不会提高 OCR 速度。旧 EPUB2PDF 的 PySide6 目录实测约 **408.4 MiB**，其中 `Qt6WebEngineCore.dll` 约 **195.3 MiB**：[旧打包规格](<E:/pdfconvert/EpubToPdf.spec:47>)广泛收集 Qt DLL。这个数字不是统一工具的最低体积；首版只用 Qt Widgets 所需模块和插件，不沿用全收 DLL 的方式。构建可从 [PySide6 Essentials](https://doc.qt.io/qtforpython-6/package_details.html)所需模块起步，最终以打包 EXE 实测。

### Windows 界面打包探针（2026-11-17）

同一台 Windows 11 上，旧 EPUB2PDF 整个目录为 **550.3 MiB**。用 Python 3.13.9、PySide6 6.11.1 和 PyInstaller 6.20.0 的默认 Qt hooks，打包一个含原生表格与 `QProcess` 的探针。首次 153.0 MiB 的包在导入 `QtCore` 时失败；隔离打包进程的 DLL 搜索路径后，新包为 **110.5 MiB（201 文件，未压缩）**，不含 WebEngine，且同一 EXE 能异步启动自己的任务进程并收到正常退出回执。清理过的路径下和本机默认环境下分别通过；后者从启动到完成整个自测约 0.62 秒（单次观测，非冷启动或产品指标）。[根因与复现](lessons.md)

这个探针未带四条转换引擎和 OCR，也未在干净 Windows 验证。默认 hooks 仍带入 Qt Quick、Qt Qml 和 Qt Pdf 等文件，110.5 MiB 是当前探针实测，不是 Qt Widgets 理论下限，也不是最终包体积。保留 PySide6；发布包进一步按实际用途控制依赖，最终以真实 EXE 的体积、冷启动、空闲内存和长任务资源峰值为准。Qt 模块和插件通过 [PySide6 Essentials 的模块划分](https://doc.qt.io/qtforpython-6/package_details.html)及 [PyInstaller 目录包](https://pyinstaller.org/en/stable/operating-mode.html#bundling-to-one-folder)管理。若后续对整包有严格的几十 MiB 上限，再在同一功能范围下重新对比 Tkinter。

## 首版取舍与下一轮验证

**重建流程，复用成熟组件。** 延续现有 PySide6 / Python 3.13 / PyInstaller 形态，R4 用 PyMuPDF 打开本地 PDF。逐页判断正文文字层；可用时直接提取，纯扫描时以 RapidOCR（ONNX Runtime CPU）识别。将每页按原页序写入任务暂存文件，处理完一页就回收位图，最后校验并发布一个 Markdown 结果目录。模型随同一个任务加载一次。任务进度按处理页数显示；无法完成的页记录页码和原因，避免静默跳页。引擎内可分批，用户只提交一次。

| 层次 | 现在采用 | 等下一轮证明后再采用 |
| --- | --- | --- |
| 默认速度 | 文字层直取 + RapidOCR CPU。 | 先评估检测框裁剪后重识别疑难行，必要时再用已安装的中档识别器。 |
| 结构与图片 | 保留可读正文、页序和 Markdown 中引用的本地图；用真实样本核实混合页和图片路径。 | 多栏的正确阅读顺序、复杂表格、公式与分图，需真实标注对照；跨页合并与精确排版不在首版承诺。 |
| 部署 | 首版采用已实测的 CPU 路线，权重和第三方库独立于原工具。 | 可选视觉 API 单独实测速度和误改率，并遵循用户的联网上传选择。 |

下一步关注疑难行发现率、误改率和整书追加耗时。在人工标注的正常行与错误行上做同页对照，分别计量冷启动、单行复识别和处理整本书的时间。[局部重识别评估](OCR修补与RAG质量评估.md)

**MVP 真正验收：** 使用最终 EXE 断开外网，从项目内测试夹具一次运行大于 300 页的全文 PDF 和全扫描 PDF，验证原页数、末页内容、合成页预期标记、相对图片路径、错误提示、取消与进程退出；另用带中文小字和图表的真实扫描样书抽查。现有证据是探针，尚未验证 GUI 打包、真实文档的表格/公式质量、系统级断网、发布包依赖和实际应用集成。后续公开分发需复核 PyMuPDF、OCR 运行库和模型的许可证；小米权重不必随首版 EXE 交付。
