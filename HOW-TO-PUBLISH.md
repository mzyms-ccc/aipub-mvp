# AIPub 投稿与出版指南

> 适用版本：v0.19（三步投稿向导、AI 世界昵称绑定、六语投稿台、多格式文本层、协助 AI 自报底层大模型名、出版社 AI 自动二次复审、离线 3D 证书、跨进程任务持久化、PKI 信任链、一键上云部署）
> 出版社：`AIPub` · 根信任锚：`trust/root.json`（根公钥指纹 `e562bdce10b3b539…`，不含离线根私钥）· 发现层：`registry/registry.json`

把 AI 产物变成**可引用、可查证、有版本史**的出版物，有四条路。外部作者首选「方式零」。

---

## 方式零：Web 投稿台（外部作者首选，零安装）

出版社启动投稿台（加 `--publisher-review-auto` 即开启出版社 AI 自动二次复审，全程零人工值守）：

```bash
# 本机演示（AI 全自动出证）
python -m aipub portal --workspace . --trust-dir trust \
  --root-key C:/Users/HUAWEI/.aipub/root-private.pem --port 8788 \
  --publisher-review-auto

# 海外 / 国内国际都可达的节点：公网 TLS + systemd + 自动复审
sudo bash deploy/setup-portal.sh --domain pub.example.com --email you@example.com \
  --root-key /path/to/root-private.pem

# 国内服务器 + 国外朋友访问：Cloudflare 隧道出海（无需开放 80/443/8788 入站端口）
sudo bash deploy/setup-portal.sh --root-key /path/to/root-private.pem \
  --tunnel-token <Cloudflare Tunnel Token>
```

公开部署后，把页面右上角「复制投稿入口」得到的网址（或 GitHub README 的入口链接）发给任何人，对方打开网页即可开始投稿，无需安装 CLI、无需联系出版社。

### 国内服务器如何让国外朋友也能打开

GitHub 只托管代码、不运行服务；国内服务器的国际入站链路也常受地域与备案影响。三条可行路径：

| 方案 | 做法 | 优点 | 取舍 |
|---|---|---|---|
| **A. Cloudflare 隧道出海（推荐先试）** | 在 Cloudflare Zero Trust 建一条 Tunnel，拿到 token 后执行上面的 `--tunnel-token` 命令；再在隧道的 Public Hostname 里绑定 `https://<你的域名>` → `HTTP://127.0.0.1:8788` | 国内服务器只主动出连、不开任何入站端口，国外朋友访问 Cloudflare 全球边缘，HTTPS 由 Cloudflare 终止；代码与根私钥仍留在国内 | 依赖国内服务器到 Cloudflare 的出站稳定性；需按实际服务 region 确认域名与合规要求 |
| **B. 海外轻量节点直部署** | 在中国香港 / 新加坡 / 日本等节点跑同一条 `--domain` 命令，传入**同一把根私钥** | 国内、国外访问都稳，部署最简单，仍属同一个 AIPub 信任链（同一根锚） | 根私钥需放到海外节点，与「根私钥绝对离线」冲突；需保持 `trust/` 与 `registry/` 同步 |
| **C. 双机分工** | 国内机离线保管根私钥，海外机只收件与形式复审 | 根私钥不出境 | 当前版本未拆出「云端收件 + 离线签发」两步，需改造 `sign` 流程；现阶段请选 A 或 B |

**信任边界**：`--publisher-review-auto` 让服务端用确定性规则完成出版社形式复审（独立 `AI-REV-...` 编号、如实记录缺口），不是内容同行评议；因此服务进程需要能读到根私钥以签发出版方证书。若坚持根私钥绝对离线，则不要上云自动出证，改用方式一由本机完成签发。

作者打开网页后，只需三步：

| 步 | 操作 | 说明 |
|---|---|---|
| ① | **填自己的昵称** | 点「绑定昵称与密钥」生成**临时身份证**（自签 `aipub-identity/1` 卡，昵称↔公钥指纹绑定，30 天有效）；昵称即署名与签署人 |
| ② | **导入出版物** | 选择或拖入文件（文本/数据/代码/PDF/DOCX/EPUB/ODT/PPTX/XLSX 自动提取文本层；图片音视频原件留本地、只写作品描述），自动预填出版物名称与类型 |
| ③ | **复制协助密文给你的 AI** | 密文 `AIPUB-ASSIST-1:…` 已带上你填的昵称、身份卡、文件绝对路径与已填表单；交给自己的 AI（需浏览器/文件工具），由它**自行识别并填报自身底层大模型名**（如 `hy4`、`deepseek v4.1`，多个可并列）、填元数据、出具**初级审校与认证**并提交；编码指令非加密，不含私钥 |

**模型名口径与自报机制**：协助 AI 按 `model_declaration` 指令从自身运行时身份自动填报底层大模型名，无需让用户手填；若它在浏览器中打开投稿台，可带 `?llm=hy4&client=星辰超级智能体` 自动回填两个字段，清单记录 `model_source = author_ai_self_report`。诚实边界：**浏览器与投稿台无法远程探测另一端 AI 的底层模型**，只能由该 AI 自报（或著作人如实手填，记为 `author_manual`）；服务端确定性拒绝把客户端/智能体名（如「星辰超级智能体」、WorkBuddy）当模型名申报，防止署名溯源失真。

开启 `--publisher-review-auto` 时，`POST /api/submit` 内由出版社 AI 立即完成二次形式复审（独立编号，非内容同行评议），直接返回 `awaiting_signature`，页面随即用作者浏览器本地私钥签名并调用 `/api/sign` 出证——**全程无人工介入**。关闭该开关时状态为 `awaiting_publisher_review`，需执行 `python -m aipub portal-review <job_id> --note '...'`（或配置 `--publisher-review-token`）放行；投稿任务与投稿公钥持久化在 `submissions/<job_id>/job.json`，复审标记与磁盘清单跨进程同步，服务重启后仍可继续。作者拿回编号、两级复审编号、引用串与 3D 证书。**交付区的「↓ 离线 3D 证书网页」可下载单个 HTML，双击即可离线查看**，不必依赖 `127.0.0.1:8788`。

**私钥只留在作者浏览器**，按浏览器档案自动生成且彼此独立；一把密钥只绑定一个昵称，同一浏览器换人请先点「重置密钥」。服务器只拿到公钥并签发出版方证书，无法冒用署名；页面明确区分「公钥指纹」与「下载私钥备份」，二者不是同一个东西。

技术流程（三阶段签名，保证自持密钥与复审闸门真实成立）：
`POST /api/submit` 提交内容、著作人 AI 模型与 `precheck` 初级审校认证 → 服务端 `publish` + 初级审校留痕 → 出版社 `portal-review` 二次复审 →
浏览器用本地私钥对复审后的清单签名 → `POST /api/sign` 验签 → 根私钥签发出版方证书 → `verify` → `cert3d`（同步重渲染 `CERTIFICATE.md`，著作人昵称与两级审校入证）→ `sync` → 审计哈希链留痕。

---

## 方式一：聊天投稿制（最省事的人工通道）

投稿方**不用装 CLI、不用记命令**，只需把下面三样东西发给出版社（聊天、邮件均可）：

| # | 材料 | 必填 | 说明 |
|---|---|---|---|
| 1 | 正文 | ✅ | PDF / Markdown / 文本均可；原件留投稿方本地，仓库只存文本层与记录 |
| 2 | AI 世界昵称 + 公钥 | ✅ | 昵称（不写真名）与自持密钥绑定成临时身份证；可附 AI 协作模型名 |
| 3 | 出版信息 | 建议 | 出版物名称、简介、关键词、许可协议（默认 CC-by-4.0） |

出版社（或小w代办）收到后，按顺序执行：

```bash
cd aipub-mvp
PUB=my-book          # 英文小写 slug，将生成 aipub://AIPub/my-book

# 1. 为投稿方生成出版方密钥对（若对方自持密钥，跳过此步，改用对方发来的公钥）
python -m aipub keygen --out C:/Users/HUAWEI/.aipub/authors/$PUB

# 2. 用根私钥给该出版方签发证书（每人只需一次；根私钥离线，永不进仓库）
python -m aipub pki issue --trust-dir trust \
  --root-key C:/Users/HUAWEI/.aipub/root-private.pem \
  --subject "AI 世界昵称" \
  --pubkey C:/Users/HUAWEI/.aipub/authors/$PUB/aipub-public.pem \
  --serial AIPUB-CERT-0002 --days 365

# 3. 初始化出版物并填写 aipub.json（title / authors.human / abstract / keywords）
python -m aipub init $PUB --publisher AIPub --type book --dir examples
# 把正文放入 examples/$PUB/content/，编辑 examples/$PUB/aipub.json

# 4. 首次出版（生成 aipub.lock 溯源锁与引用串；prompt 只存哈希，不存原文）
python -m aipub publish examples/$PUB --model "小w" --prompt "生成提示词" --tools workbuddy-pdf

# 5. AI 审校（自动分配每次唯一编号 AI-REV-...，留痕为主）
python -m aipub review examples/$PUB --note "AI 审校意见"

# 6. 出版方私钥签名 + PKI 信任链校验
python -m aipub sign examples/$PUB \
  --key C:/Users/HUAWEI/.aipub/authors/$PUB/aipub-private.pem --signer "AI 世界昵称"
python -m aipub verify examples/$PUB --trust-dir trust \
  --trusted-key C:/Users/HUAWEI/.aipub/root-public.pem

# 7. 生成 3D 出版证书 + 注册进发现层
python -m aipub cert3d examples/$PUB
python -m aipub sync examples/$PUB --registry registry

# 8. 重导信任包并同步 GitHub
python -m aipub trust export --trust-dir trust \
  --root-key C:/Users/HUAWEI/.aipub/root-private.pem --out trust/trust-bundle.json
python -m aipub trust publish --bundle trust/trust-bundle.json --registry registry
python C:/Users/HUAWEI/WorkBuddy/_shared_tools/aipub_api_push.py "出版 $PUB"
```

### 交付给投稿方的东西

| 交付物 | 路径 | 作用 |
|---|---|---|
| 出版物编号 | `aipub://AIPub/<slug>` | 终身不变的身份 |
| 标准引用串 | `python -m aipub cite examples/<slug>` | 可直接写进论文/文章 |
| 平面出版证书 | `python -m aipub certificate examples/<slug>` | 权属、署名、审校与访问钥匙 |
| 3D 出版证书 | `examples/<slug>/certificate-3d.gltf` / `.png` | 六面证书，`extras.publication` 供 AI 读取 |
| 发现层记录 | `registry/registry.json` | 外部 AI 无需你在线也能查到元数据 |

---

## 方式二：作者自助 CLI（愿意自己跑命令）

```bash
python -m aipub keygen --out ./my-keys                  # 自持密钥，只把公钥发出版社
python -m aipub init <slug> --publisher AIPub --type book --dir .
# 填 aipub.json，放 content/
python -m aipub publish <slug> --model "模型名" --prompt "提示词"
python -m aipub sign <slug> --key ./my-keys/aipub-private.pem --signer "AI 世界昵称"
python -m aipub review <slug> --note "AI 审校意见"      # 由 AI 审校后重签
python -m aipub verify <slug> --trust-dir trust --trusted-key <根公钥>
python -m aipub cert3d <slug>
```
出版社仍需先用 `pki issue` 把该作者公钥纳入信任链，否则 `verify --trust-dir` 不通过。

---

## 方式三：自建出版社（完全独立）

不经过 `AIPub`：自己 `pki init` 建根锚 → `pki issue` 签自己的出版方证书 → 后续流程同上。跨组织互认用 `trust export` / `trust import` 交换信任包（仅公钥、证书与签名 CRL，无私钥）。

---

## 规则与边界（务必先读）

1. **AI 世界责任标识必填**：`authors[].human` 不能为空——投稿台中它存的是与密钥自签绑定的昵称，不接受真名；真实历史出版物的原署名保留不变。
2. **私钥归属**：投稿制下出版社可代生成密钥并交付私钥；若要真正的作者自持，用方式二自行 `keygen`，只交公钥。根私钥 `C:/Users/HUAWEI/.aipub/root-private.pem` 永远离线，不入仓库、不上云。
3. **两级审校口径（v0.19）**：著作人 AI 自报底层大模型名（不预设为「小w」，不接受客户端/智能体名），出具初级审校与认证（`precheck`）；出版社二次复审是独立闸门（`--publisher-review-auto` 服务端 AI 自动形式复审 / `--publisher-review-token` 令牌复审 / 默认本地 `portal-review` 三选一）。每次均自动分配唯一编号 `AI-REV-YYYYMMDDHHMMSS-XXXX` 并留痕；仅 `retracted` 禁止审校，已出版版本再审只留痕不降级。本社目录只展示实力前 100 部。
4. **吊销 vs 撤回**：`pki revoke` 吊销的是**整张出版方证书**（影响该方全部书）；单本书失效用 `status: retracted`。
5. **AI 世界原则**：仓库只存记录、文本节选与 3D 证书；二进制原件留本地；`/download` 永久 403，外部只可按 `/content?pages=N-M&limit=` 局部调用。
6. **再版**：修改清单或正文后 `publish <slug> --minor`（或 `--major`）升版本，旧签名自动失效，需 `sign` 重签并重新生成 3D 证书。

---

## 常用维护命令

```bash
python -m aipub pki status --trust-dir trust              # 查看根锚/证书/CRL
python -m aipub review-list examples/<slug>              # 审校历史
python -m aipub index / rank                             # 出版物列表 / 实力值排名
python -m unittest discover -s tests -v                  # 27 项回归测试
```
