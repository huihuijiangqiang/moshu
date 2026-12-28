# 墨枢 · Moshu

**给长篇小说作者的开源 AI 写作工作台。** 从一句灵感写到连载后期，你可以边写边改大纲，随手查人物和伏笔，逐段决定哪些 AI 草稿值得留下。完稿后可导出电子书，也可以把章节拆成漫剧分镜。

[在线预览](https://ms.moshu-novel.com/) · [下载发布包](https://github.com/huihuijiangqiang/moshu/releases) · [写第一章](#写第一章) · [长篇续写](#长篇续写) · [系统截图](#系统截图) · [Windows 安装](#windows-安装) · [本地部署](#本地部署)

![墨枢长篇小说创作工作台](docs/assets/moshu-overview.png)

## 写第一章

想先看界面，可以打开[在线预览](https://ms.moshu-novel.com/)。要保存自己的稿件，可以使用已接入后端的站点，或[安装 Windows 版](#windows-安装)。手写、改稿和导出都可以在本机完成。使用 AI 时再接入模型服务。

在首页点 **进入工作台**，登录后在 **作品库** 点 **新建作品**。第一次用，可以从一个让主角进退两难的问题开始。

> 机甲维修师林岫在一台报废机甲里找到明天的战斗录音。她听见自己下令，击沉那艘正赶来救她的船。

1. **一句灵感**　写下主角、意外和选择，限 8～180 字。
2. **题材与模板**　选读者方向、目标平台、题材和模板。上面的故事可以选「女频」「星际机甲」「谜团追索」，再加最多 3 个内容标签。
3. **设定与总纲**　点 **自己填写设定**，填好书名就能继续。想让 AI 起草时，点 **生成设定与总纲**，核对分卷总纲和前三章章纲。把「她发现了秘密」改成一个能写出来的动作，比如「她剪断通讯线，录音里却多了一句她刚说过的话」。改好后点 **确认故事骨架**。
4. **创建作品**　点 **仅创建作品** 直接开写，或点 **创建作品并生成第一章** 获取候选稿。生成总纲和生成首章是两次独立的模型调用，可能分别产生费用。想全程自己写，选 **自己填写设定 → 仅创建作品**。

**草稿在哪里？** 在写作台选回原章节，打开右侧 **候选**。也可以从 **任务中心 → 待采纳 → 审阅候选** 直接找到对应稿件。逐段 **接受** 或 **拒绝**，误点可 **撤销**。长稿可勾选 **只看待定**，处理完所有段落后点 **采纳到正文**。审阅已有候选不会重新生成。

**想自己写下一章？** 点章节栏的 **＋** 新建章节，直接写正文。也可以选中一段文字，使用 **扩写**、**润色** 或 **按我的风格**。改动重要选段前建议先保留原文。

**想控制这一章的节奏？** 打开 **写作台 → AI → 生成参数**，先选 **章节作用**。追击、谈判适合「推进剧情」，一场大战后的安葬或和解可以选「事件余波」。收尾时选「全书终章」，让模型把重点放在回收悬念和人物的最终选择上。还可以调对白密度、选择是否使用已绑定的风格档，并在 **本章要求** 写下具体限制。

> 她的右手还不能握紧。让她在一顿饭里发现弟弟已经退了自己的船票。整章不切换视角。

在 **预览提示词** 核对本章要求、参考原文、模型和费用来源。目标字数是写作参考，模型可能写长或写短。切换章节会清空本章要求，长期有效的规则请写入章纲或设定库。

> 开书前请看向导显示的模型和费用来源。启用[个人模型](#模型与可选服务)后，开书、正文和润色由你的服务商计费。使用外部服务时，提示词中的正文片段和设定会发送给相应服务商。投稿或团队创作前，请确认作品允许这样使用。

## 连载与改稿

| 写作中遇到的问题 | 在墨枢里怎么做 |
| --- | --- |
| 写到一半想换结局 | 打开 **写作台 → 章纲 → 修改章纲**。已有正文时，选 **仅更新计划**，或用 **更新计划并标记正文** 提醒自己回头修稿。两种操作都保留原文。 |
| 想让一场戏有转折 | 在 **大纲** 的场景卡中写清视角、地点、目标、阻力和转折，给下一场留下具体问题。 |
| 想知道续写会带上哪些前情 | 打开 **写作台 → AI → 预览提示词**，在 **本章参考** 展开人物设定、前情摘要和相邻章节原文。若提示裁剪，先核对关键段落，再决定是否调整 **生成参数 → 上下文范围**。预览可能调用向量服务，不生成正文、不扣写作积分。 |
| 忘了谁知道这个秘密 | 在 **设定库** 维护人物、势力、物品和关系。写作时打开 **资料 → 全部** 搜名字或别名，在正文用 `@` 引用设定。 |
| 担心时间穿帮或漏收伏笔 | 用 **故事时间线** 核对事件先后，在 **大纲** 记录伏笔的埋设与回收计划。打开 **一致性守卫** 查看冲突证据，回到对应正文或时间线核实。 |
| 想减少重复句式 | 在 **风格档** 选择本书风格。打开 **AI 来源账本 → 本章 → 自然化审查 → 扫描本章**，逐条选择 **保留原文** 或 **采纳候选**。 |
| 想请编辑看一版 | 先在作品的团队页面分配权限，再进 **写作台 → 审稿 → 提交审稿**。每轮意见绑定提交时的正文版本，可从段落批注回到原文。 |
| 想找回改动前的文字 | 等正文同步完成，打开 **正文版本历史** 比对旧稿。点 **恢复这一版 → 确认恢复** 会新增一个版本，历史仍可查。 |
| 断网或在两个窗口改过同一章 | 重新打开原浏览器里的章节，按时间选择本地稿。先看首处差异或 **全文对照**，可先 **下载本地稿 TXT**。点 **恢复本地草稿** 后会自动同步，其他副本会保留。 |

### 核对人物出场和时间顺序

在 **设定库** 给人物填写正式姓名和文中常用的别名。在人物详情里点出场记录，可以回到对应章节。如果写了很多章才补设定，打开 **一致性守卫 → 补齐设定关联**，用当前正文已提取的事实重新匹配。只补名称唯一、已确认的条目，保留原有关系，不改正文，也不调用模型。同名人物需要作者核实。

**一致性守卫** 会分别显示提取了多少条事实、多少条关联设定、多少条有明确时序。章节顺序可能包含倒叙和插叙。只有相对时间又缺少参照时，系统不会用章节编号推算日期。没有告警时，也请回到正文核对人物何时得知秘密、关键物件何时易手。

### 让助手接着本书的剧情出主意

从作品内打开 **AI 助手 · 受控任务**，试着发一条具体的要求。

> 调整第二章章纲。林岫要验证录音的日期，为此必须拆掉唯一能让机甲返航的零件。让她在章末证明录音是真的，但先别揭开救援舰的秘密。

助手会参考本书最多 40 卷的卷纲、最近 6 章的计划与摘要，以及最多 40 条已确认设定。正文只取最后一个已写章节的末尾 6,000 字。私人笔记不会传给助手。涉及早期伏笔时，最好写明章节和关键事实。

在 **任务提案** 中逐项选择 **批准并执行** 或 **拒绝**。助手可以提议创建章节、更新章纲、新建设定或发起一致性扫描。改正文仍在写作台完成。

## 长篇续写

普通章节可以直接点 **按章纲生成整章**。需要分几次写完一章时，打开写作台右侧的 **长篇**。**一个计划对应当前一章**，整本书按章推进。

1. 设定目标字数和每段字数，每段目标可选 800～32,000 字。填写本轮补充要求，点 **创建长篇计划**。
2. 点 **生成下一段**，或选 **连续生成剩余**。连续模式靠当前页面逐段排队，请保持这一章打开。暂停只会停止后续排队。
3. 点 **合并已完成段落** 或 **合并全部候选**，再到 **候选** 审阅和采纳。

| 遇到的情况 | 接下来怎么做 |
| --- | --- |
| 关掉了页面，或切到了别章 | 回到原章节的 **长篇** 查看已保存进度，从第一段未完成的内容继续。 |
| 分段显示「需要重试」 | 点 **重试当前段**，从该段已保存的内容继续。 |
| 普通章节写到一半中断 | 在 **候选** 打开中断稿，设置 **追加字数** 和 **续写要求**，点 **从末尾继续**。会发起新的模型请求，并把接续结果存成另一份候选。原稿保留，采纳前请检查衔接处。 |
| 失败段已超长，无法继续追加 | 点 **清空并重写** 并确认，只有该失败段的内容会被清除，且无法撤回。之后还要点一次 **生成下一段**。 |
| 单章进入分页阅读 | 单章正文超过 10 万字符，或段落与排版过于复杂时，写作台会切换到只读模式。可翻页、输入页码或从批注定位。要继续编辑或插入候选，需先把超长内容拆成常规章节。 |

手机小屏上可以阅读正文和候选，审阅与采纳请回到电脑操作。临时想到情节，可点 **记一条灵感**，保存后再离开。

## 交稿与备份

**导出** 默认只含已保存的正文，跳过空章和未采纳的候选。遇到「发现未同步的本地草稿」或保存失败，先核对两份内容，再同步或重试保存。

| 交付目标 | 操作 |
| --- | --- |
| 只交正文 | 选 TXT 或 Markdown，可合并为一个文件或分章打包 ZIP。 |
| 交给编辑或电子阅读器 | 选 DOCX 或 EPUB，单文件包含书名、章名与正文。 |
| 附带创作资料 | 按需勾选 **大纲与章纲**、**设定库** 或 **保留空章标题**。大纲会包含未写章节的计划和备注，公开投稿前请核对。 |
| 单独留存来源记录 | 在 **AI 来源账本** 选择 **本章** 或 **全书**，点 **导出** 保存 JSON。 |
| 给作品留一个可恢复的副本 | 点 **下载作品备份** 保存备份 ZIP，含当前正文、每章最近 50 个正文版本、章纲历史、设定关系和自己的笔记。**从备份恢复** 接受备份 ZIP 和旧版 JSON，会新建作品，原书保持不变。 |

**分章投稿包** 只供阅读和交稿。请把含有修订历史和私人笔记的 **作品备份** 单独保管。作品备份不含未采纳的候选和漫剧图片。自行部署时，还要单独备份数据库、私有素材目录和加密密钥。

## 漫剧分镜

1. 在 **漫剧分镜 → 批量规划漫剧** 选起止章节、每集 1～3 章和单集目标时长，点 **建立草案**。系统会跳过当前改编已覆盖的章节。
2. 每集默认拆成 3 场、12 个镜头。草案依据标题、摘要、章纲和已确认设定生成。对照原文调整景别、动作、对白和画面提示词。
3. 给出场人物建立视觉档案，补齐 **外观锚点** 和 **服装与道具**，锁定档案。可以上传已有全身图，也可以预览提示词和积分后生成全身图。
4. 逐镜头 **生成画面** 或 **上传画面**。核对人物、服装和道具的连续性，确认素材后点 **检查本集**。根据提示补齐缺项，再点 **下载制作包**。

批量规划只建草案，不会自动出图或扣出图积分。制作包为 JSON。当前支持静态分镜，暂未接入视频合成、配音和字幕时间轴。

## 系统截图

| 作品库 | 写作台 |
| --- | --- |
| ![作品库](docs/assets/screenshots/shelf.png) | ![写作台](docs/assets/screenshots/writer.png) |

| 设定库 | 一致性守卫 |
| --- | --- |
| ![设定库](docs/assets/screenshots/codex.png) | ![一致性守卫](docs/assets/screenshots/guard.png) |

| 拆书分析 | 用量与计费 |
| --- | --- |
| ![拆书分析](docs/assets/screenshots/deconstruct.png) | ![用量与计费](docs/assets/screenshots/usage.png) |

<details>
<summary>用参考稿分析节奏，或查看模型用量</summary>

- **拆书分析** 支持上传有权使用的 TXT、Markdown、DOCX 或 EPUB，单文件最大 10 MB。可查看章节结构和节奏节点，分析结果不会写入当前作品。
- **用量与计费** 可查看账户额度和模型用量。站点启用支付并发布商品后，才会显示相应购买入口。

</details>

## Windows 安装

1. 在 Windows x64 安装并启动 [Docker Desktop](https://docs.docker.com/desktop/setup/install/windows-install/)，切换到本机 Linux 容器，使用 Compose 2.30 或更高版本。
2. 在 [Releases](https://github.com/huihuijiangqiang/moshu/releases) 选择带桌面安装包的版本。下载文件名以 `-setup.exe` 结尾的安装包，按向导安装，或完整解压同版便携 ZIP 后运行 `Moshu.exe`。请用同版 `SHA256SUMS.txt` 核对下载文件。
3. 首次启动时填写本机管理员姓名、邮箱和密码，点 **创建并启动**。程序会导入随包提供的服务镜像，初始化数据库，再打开浏览器。首次启动需要几分钟。默认端口被占用时，请使用启动器给出的地址。
4. 登录后点 **新建作品 → 自己填写设定** 即可手写。想使用 AI，可在 **我的模型服务** 配置个人模型。后台抽取与一致性检查等功能另需平台配置。

默认数据目录为 `%LOCALAPPDATA%\Moshu\Desktop`。如需自选位置，用 `Moshu.exe --data-dir "<数据目录>"` 启动，以后使用同一目录。运行 `Moshu.exe --stop` 可停止服务，自选目录时一并传入 `--data-dir`。关闭网页后，服务仍在后台运行。

升级前请先停止服务并备份整个数据目录，妥善保存其中的 `server.env`。已有账号和作品保存在数据目录，卸载程序后仍会保留。请勿把这个目录或密钥发到公开的 Issue。

## 本地部署

以下步骤供源码部署使用。Windows 安装版已由启动器完成初始化。

克隆仓库，在根目录操作。仅在 `server/.env` 不存在时复制 [server/.env.example](server/.env.example)，保留已有配置。

```bash
git clone https://github.com/huihuijiangqiang/moshu.git
cd moshu
test -f server/.env || cp server/.env.example server/.env
```

### 1. 配置平台模型和密钥

编辑 `server/.env`。模板中的网关地址、密钥和模型名都要按实际服务替换。三档可以共用同一服务。**平台文本地址填完整的接口地址**，例如 `https://api.example.com/v1/chat/completions` 或 `https://api.example.com/v1/responses`。按服务商协议选择，模型需要支持流式输出和开书所需的结构化结果。

```dotenv
MODEL_GATEWAY_MAIN_URL=https://api.example.com/v1/chat/completions
MODEL_GATEWAY_MAIN_KEY=<平台密钥>
MODEL_GATEWAY_CHEAP_URL=https://api.example.com/v1/chat/completions
MODEL_GATEWAY_CHEAP_KEY=<平台密钥>
MODEL_GATEWAY_PREMIUM_URL=https://api.example.com/v1/chat/completions
MODEL_GATEWAY_PREMIUM_KEY=<平台密钥>
GENERATION_GATEWAY_TIER=main
GENERATION_MODEL=<正文模型ID>
CONSISTENCY_GATEWAY_TIER=main
CONSISTENCY_SUMMARY_MODEL=<摘要模型ID>
CONSISTENCY_EXTRACTION_MODEL=<事实抽取模型ID>
```

- **首次源码部署**　分别生成两份独立的随机密钥，填入 `JWT_SECRET_KEY` 和 `CREDENTIAL_ENCRYPTION_KEY`，每份至少 32 个字符。可分别运行 `openssl rand -hex 32`。妥善保管后者，直接替换会导致已保存的个人模型密钥无法解密。
- **首次建站**　在任何人注册前，临时添加 `BOOTSTRAP_TOKEN`。请用 `openssl rand -hex 32` 或密码管理器单独生成至少 32 位随机字母和数字。只有用户表为空时才能通过引导接口创建首位超级管理员。已有账号的站点跳过初始化。
- **数据与端口**　[本地 Compose](docker-compose.yml) 从仓库根目录的 `.env` 读取 `MOSHU_*` 变量。可用 `MOSHU_FRONTEND_HOST_PORT` 调整前端端口，用 `MOSHU_POSTGRES_DATA_DIR`、`MOSHU_REDIS_DATA_DIR`、`MOSHU_PRODUCTION_ASSET_DATA_DIR` 指定数据和私有图片目录。Linux 下素材目录需允许容器用户 `10001:10001` 写入。

### 2. 启动并检查

在仓库根目录执行以下命令。

```bash
docker compose up -d --build
docker compose ps
curl -fsS http://127.0.0.1:8080/api/health/ready
```

默认前端端口为 `8080`，API 为 `8000`。启动时自动执行数据库迁移。就绪接口返回 `ready` 说明 PostgreSQL、迁移和 Redis 检查通过。模型连通性、额度和后台任务需要分别验证。

**浏览器登录** 建议前端与 `/api/` 使用同一域名，通过 HTTPS 访问。普通 HTTP 仅用于本机回环地址。反向代理需保留浏览器来源、请求主机、`X-Moshu-Browser` 和响应的 `Set-Cookie`。浏览器只在内存中使用访问令牌，刷新凭据由 `HttpOnly`、`SameSite=Strict` Cookie 管理，HTTPS 下还会设置 `Secure`。请勿缓存登录响应、作品导出和备份。

### 3. 初始化管理员与额度

在仓库根目录打开终端。下面的命令通过 API 容器内的 `POST /auth/bootstrap` 创建首位管理员。它从容器环境读取临时令牌，交互输入姓名、邮箱和 8～128 位密码，只打印状态码。

```bash
docker compose exec api python -c "
import getpass, os, httpx
data = dict(name=input('Name: '), email=input('Email: '),
            password=getpass.getpass('Password (8-128): '),
            bootstrap_token=os.environ['BOOTSTRAP_TOKEN'])
r = httpx.post('http://127.0.0.1:8000/auth/bootstrap', json=data, trust_env=False, timeout=30)
print(r.status_code)
"
```

1. 返回 `201` 后，立即从 `server/.env` 删除 `BOOTSTRAP_TOKEN`。源码部署执行 `docker compose up -d api worker dispatcher beat` 使配置生效。
2. 用刚创建的账号登录[本机工作台](http://127.0.0.1:8080/workspace)，打开 **系统管理 → 用户与权限**。首位管理员的初始额度为 **0**。给要使用平台模型的账号设置 **总额度** 和 **剩余额度** 并保存。新注册用户的额度可在 **运行配置 → 每月默认额度** 设置。
3. 点 **新建作品**，确认能生成故事骨架和第一章候选，再到 **用量与计费** 核对记录。真实生成会调用模型供应商，可能产生费用。

**公网部署** 请按[生产部署指南](deploy/production/README.md)使用独立配置和生产 Compose。默认反向代理或 Tunnel 指向服务器本机 `http://127.0.0.1:5180`。配置实际访问域名，勿将环境文件、商户证书、模型密钥、用户稿件或数据卷提交到仓库。

## 模型与可选服务

<details>
<summary>个人模型服务（BYOK）</summary>

1. 打开 **我的模型服务**，填写服务名称、公网 HTTPS 基础地址（例如 `https://api.example.com/v1`）和密钥。选择 **Chat Completions** 或 **Responses**。个人服务不接受本机地址、内网地址或 Docker 服务名。
2. 点 **获取模型列表**，或手填服务商提供的模型 ID。根据模型参数设置上下文窗口、最大输出和安全余量。能列出模型只表示目录可读。
3. 保存后点 **测试连接**，系统会用选中的模型发一次真实的短请求，服务商可能收取费用。核对返回的协议、模型和用量，再确认页面 **当前生效** 指向个人服务。
4. 启用后，开书规划、正文和润色走个人服务。后台设定抽取与一致性检查仍需站点配置。个人密钥在服务端加密保存，更换服务地址需重新录入。
5. 个人模型显示「站内不扣积分」时，上游服务商仍可能计费。平台模型显示的预留积分供下发前核对，结算后到 **用量与计费** 查看明细。如果预览后更换模型、停用个人配置或在另一窗口更新密钥，写作台会提示重新确认。分段任务在排队期间发现配置变化会暂停，确认后再点 **重试当前段**。

</details>

<details>
<summary>本地 Ollama 与旧作品向量回填</summary>

```bash
docker compose --profile local-embedding up -d ollama
docker compose exec ollama ollama pull qwen3-embedding:0.6b
```

如果 Docker 已能使用 NVIDIA 显卡，可以执行 `docker compose -f docker-compose.yml -f docker-compose.gpu.yml --profile local-embedding up -d --no-deps ollama` 启用 GPU 加速。

在 `server/.env` 配置向量服务。使用独立远程服务时也可填完整的 `/embeddings` 地址。

```dotenv
EMBEDDING_GATEWAY_URL=http://ollama:11434/v1
EMBEDDING_GATEWAY_KEY=local-ollama
EMBEDDING_MODEL=qwen3-embedding:0.6b
EMBEDDING_DIMENSIONS=2048
EMBEDDING_SOURCE_DIMENSIONS=1024
EMBEDDING_REQUEST_TIMEOUT=120
```

库中向量维度为 2048。上述配置将 1024 维结果补零到 2048 维。原生 2048 维模型请留空 `EMBEDDING_SOURCE_DIMENSIONS`。本地向量计算只覆盖检索，正文、摘要和图片仍使用各自的模型服务。

改动后按前述方式重新加载服务。切换模型后系统会排除旧向量，请在设定库点 **重新索引**。索引也可用下列 API 管理，走前端代理时在路径前加 `/api`。

- `POST /codex/{project_id}/backfill-embeddings` 分批回填缺失或过期的设定向量，已完成批次可保留。
- `GET /projects/{project_id}/chapter-chunks/status` 查看当前版本的分块、向量完成度和排队情况。
- `POST /projects/{project_id}/chapter-chunks/reindex` 由有项目管理权限的成员发起异步重建。该操作不会改写正文或版本历史。

</details>

<details>
<summary>图片生成、找回密码与支付</summary>

| 服务 | 站点配置 |
| --- | --- |
| 人物与分镜图 | 设置 `IMAGE_GATEWAY_URL`、`IMAGE_GATEWAY_KEY`、`IMAGE_GATEWAY_MODEL` 和每张图的 `IMAGE_GENERATION_CREDITS`。默认价格为 0，关闭付费出图。图片网关需支持 `POST /images/generations` 并返回 `data[0].b64_json`。API 和 worker 需共享私有素材目录。 |
| 找回密码 | 配置 `SMTP_*` 及对外访问地址。本地 Compose 使用根目录 `.env` 的 `MOSHU_PUBLIC_APP_URL` 和 `MOSHU_CORS_ORIGINS`。在 **系统管理 → 运行配置** 检查密码邮件状态。 |
| 微信支付与支付宝 | 配置商户身份、密钥、验签材料和公网 HTTPS 回调地址，再由管理员发布积分商品。详见[计费说明](docs/BILLING_CN.md)和[配置模板](server/.env.example)。 |

</details>

## 常见问题

| 现象 | 优先检查 |
| --- | --- |
| 注册提示 `BOOTSTRAP_REQUIRED` | 空站点已设置引导令牌，先完成管理员初始化。已有用户时，初始化接口会返回 `BOOTSTRAP_ALREADY_COMPLETED`。 |
| 开书停在「设定与总纲」或返回 `502` | 先检查就绪接口。若正常，核对 `POST /api/projects/wizard/plan` 的响应和 `docker compose logs --tail=100 api`，确认当前使用的模型 ID、鉴权和接口协议。个人模型可先在 **我的模型服务** 测试连接。 |
| 生成返回 `402`，提示额度不足 | 看 **用量与计费** 的剩余额度，确认使用的是平台服务还是个人服务。 |
| 登录后又回到登录页 | 确认浏览器允许本站 Cookie。非本机访问请使用 HTTPS，检查站点地址和代理是否一致。不要混用 `localhost`、`127.0.0.1` 和外部域名。 |
| 任务一直排队 | 先到 **任务中心** 查看状态。自行部署时再查 `docker compose ps` 和 `docker compose logs --tail=100 worker dispatcher beat`。进程仍存活时，容器不会仅因 `unhealthy` 自动重启。 |
| 分镜有提示词却没有图片 | 先锁定出场人物的视觉档案，再点 **生成画面**。检查图片网关、积分定价、账户余额和 worker 状态。 |

## 开发与验证

前端使用 Vue 3、TypeScript 和 Tiptap。后端使用 FastAPI、SQLAlchemy、PostgreSQL 16 与 pgvector。Redis 和 Celery 负责异步任务，`dispatcher` 投递待处理事件，`worker` 执行生成、索引与一致性任务。

### 长篇上下文怎样选择材料

- **正文生成** 结合本章计划、场景、时间锚点、常驻设定、近期正文和历史摘要。远距检索结合名称、别名和向量召回，过滤过期正文版本与未来章节。历史文本按引用材料处理。向量服务超时时，会在本书已保存的早期正文中按字词查找线索。可在 **预览提示词** 查看远距原文来源和检索缺口。
- **上下文预算** 先按模型窗口预留输出和安全余量。智能模式根据资料量选择 64k、128k 或最高 208k token 的材料预算。请按实际模型调整 `GENERATION_CONTEXT_WINDOW_TOKENS`、`GENERATION_MAX_OUTPUT_TOKENS` 和 `GENERATION_CONTEXT_SAFETY_MARGIN_TOKENS`。
- **分段校验** 检查篇幅、必要事实和段落边界重复。流式响应缺少相应协议的完成信号，或达到输出上限时，已收到的内容会保留为中断候选。候选里的规划覆盖报告可帮助核对线索，情节是否兑现仍需作者判断。

参见[上下文装配代码](server/memory/assembler.py)、[助手读取范围](server/services/agent_context.py)、[长篇一致性设计](docs/architecture/long-text-consistency.md)和[拆书分析设计](docs/architecture/book-deconstruction.md)。

### 本地开发

前端建议使用 Node.js 22。先启动后端，Vite 默认从 `5173` 端口将 `/api` 代理到 `127.0.0.1:8000`。

```bash
cd app
npm ci
npm run typecheck
npm test
npm run dev
```

后端使用 Python 3.12+。在仓库根目录另开终端，使用 uv 安装开发依赖并运行测试。

```bash
cd server
uv venv --python 3.12
uv pip install -r pyproject.toml --extra dev
uv run --no-sync python -m pytest -q
```

首次运行会加载 `cl100k_base` 分词表。离线环境可将 `TIKTOKEN_CACHE_DIR` 指向已准备好的 tiktoken 缓存目录。未设置 `TEST_POSTGRES_URL` 时会跳过 PostgreSQL 集成测试，请为它准备启用了 pgvector 的独立测试库。

要在宿主机单独运行 API，参见[后端说明](server/README.md)。连接本地 Compose 的 PostgreSQL 时，宿主机默认端口为 `55432`，容器内为 `postgres:5432`。

<details>
<summary>模型评测与版本发布</summary>

- [模型对比脚本](server/scripts/compare_generation_models.py) 支持短样本对照，执行真实请求可能产生费用。[长篇评估脚本](server/scripts/evaluate_long_novel.py) 可检查已有生成记录的完成度、摘要、事实与向量覆盖。评测素材留在本地。
- 在同步后的 `main` 上运行 [PowerShell 发布脚本](scripts/release.ps1)，以 `-Version` 指定尚未使用的 `v主版本.次版本.修订号`。默认预览，确认后加 `-Publish` 发布。[Windows 构建工作流](.github/workflows/windows-release.yml) 会为 `v*` 标签构建 Windows 安装包、便携 ZIP 与校验文件。

</details>

## 许可

墨枢的原创代码、文档与素材采用 [MIT License](LICENSE)。第三方依赖、字体、图标、模型与其他外部资源遵循各自的许可证。
