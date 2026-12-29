# AIPub — AI 时代出版协议

> 给 AI 产物一个"出版"动作：编号、版本、人机署名、生成溯源、标准引用。
> 没有实体出版物，出版物存在于 AI 世界中——没有文件，就没有盗版。

出版社名：**AIPub**（命名空间 `aipub://AIPub/<slug>`）；根锚公钥指纹 `e562bdce10b3b539…`（只公开根公钥，不含离线根私钥）。
完整协议定义见 [SPEC.md](./SPEC.md)；别人怎么投稿出版见 [HOW-TO-PUBLISH.md](./HOW-TO-PUBLISH.md)。

## 快速开始

要求 Python 3.8+，零第三方依赖。

```bash
# 1. 初始化一个新出版物
python -m aipub init my-article --publisher your-name

# 2. 编辑 aipub.json：填作者（human 必填）、标题；把作品放进 content/

# 3. 出版（记录生成溯源，版本自动 bump）
python -m aipub publish my-article --model "Claude-Opus" \
    --prompt "写一篇关于XX的文章" --tools web-search

# 4. 引用 / 校验 / 索引
python -m aipub cite my-article
python -m aipub cite my-article --json   # CSL-JSON
python -m aipub verify my-article
python -m aipub index .
```

## 命令一览

| 命令 | 作用 |
|---|---|
| `init <名称> [--publisher X]` | 初始化出版物骨架（aipub.json + aipub.lock + content/） |
| `publish [目录] [--model M] [--minor/--major]` | 出版当前版本：校验 → 溯源入锁 → 版本 bump → 编号盖章 → 生成引用串 |
| `cite [目录] [--json]` | 输出标准引用串或 CSL-JSON |
| `verify [目录] [--trusted-key PUB.pem] [--trust-dir DIR]` | 完整性校验（字段 / id 一致性 / 溯源锁 / 引用串 / 签名 / PKI 签发链与吊销） |
| `keygen [--out 目录] [--bits 2048]` | 生成 RSA 密钥对（私钥保密、公钥公开） |
| `sign [目录] --key PRIV.pem --signer 姓名` | 用出版方私钥给清单签名（防篡改与归属证明） |
| `pki init/issue/revoke/status` | 根信任锚、出版方证书签发、吊销列表（CRL）与状态查看 |
| `trust export/import/publish` | 跨组织信任包分发（仅公钥/证书/签名 CRL） |
| `tls-cert --out-dir DIR` | 纯标准库自签 X.509 v3 TLS 证书 |
| `audit [目录] [--log FILE]` | 校验 agent 服务审计日志的 SHA-256 哈希链 |
| `index [目录]` | 列出目录下所有出版物 |
| `certify [目录] --model M --identity I` | 给模型身份签发访问认证（出版方动作） |
| `review [目录] [--editor 编号] [--note N] [--reject]` | AI 审校（自动分配唯一编号，留痕为主） |
| `review-list [目录]` | 审校历史 |
| `portal [--host H] [--port P] [--publisher-review-auto] [--publisher-review-token T]` | 启动 Web 投稿台（① 填昵称 ② 导入出版物 ③ 复制协助密文给 AI；自持密钥；`--publisher-review-auto` 开启出版社 AI 自动二次复审，全程零人工） |
| `portal-review <job_id> [--note N] [--gaps G] [--reject]` | 出版社二次复审闸门（通过后著作人才能签名出证） |
| `sync [目录] [--registry R]` | 注册出版物到中心化 registry（发现层） |
| `lookup <编号> [--registry R]` | AI 端按编号查 registry（本地不在线也能查） |
| `certificate [目录]` | 出版证书（交付著作人的出版凭证，publish 自动生成） |
| `cert3d [目录]` | 3D 出版证书（六面 glTF/GLB + 等轴测 PNG，真实数学字体字形 + 内容驱动图案，AI 可读底层） |
| `call [目录] --model M --identity I` | 模型调用出版物（须先认证；每身份首次调用计 1 实力值） |
| `rank [目录]` | 按实力值排名列出出版物 |
| `register-identity --model M --owner O [--alias A]` | 登记模型身份与 ASCII 别名到注册表（身份识别） |
| `serve [目录] [--port N] [--host H] [--tls-cert C --tls-key K] [--trust-dir D] [--audit-log F]` | 启动 agent 访问模式（非本机监听强制 TLS；实时 PKI 校验；哈希链审计） |

**agent 模式接口**：`/content?pages=10-15&limit=8000`（局部取用，单次上限 8000 字符）、
`/search?q=`（检索）、`/download`（**永久 403**——AI 世界不提供下载通道）。
二进制原件永不进入 AI 世界，只有文本层可被查询。
按 `(model, identity)` 令牌桶限流（默认容量 60、回填 1/秒，超限 429 + `Retry-After`；
可用 `AIPUB_RATE_CAPACITY` / `AIPUB_RATE_REFILL` 调整）。

**非对称签名**：`aipub keygen` → `aipub sign [目录] --key aipub-private.pem --signer 姓名`
→ `aipub verify [目录] --trusted-key aipub-public.pem`。
签名覆盖出版事实字段（排除运行态 `power`/`called_by`），任何清单内容变更都会使旧签名失效；
纯标准库 RSA-2048 + SHA-256（PKCS#1 v1.5），零第三方依赖。

**3D 证书浏览器查看**：`python -m http.server 8123` 后打开 `cert-viewer.html`（纯立方体、无常驻 UI，拖动旋转；固定边长不做缩放变形；`?cert=1` 或 `?cert=珊瑚特辑` 切换证书）。**离线直开**：`python -m aipub cert-html examples/sea-fish-atlas`（可传多个目录合并，或 `--out 指定.html`），产出的 `CERTIFICATE-3D.html` 把六面纹理与出版物数据全内嵌，双击或 `file://` 打开即可，无需投稿台服务。

## 一份出版物长什么样

```
my-article/
├── aipub.json      # 出版记录：编号、版本、人机署名、生成溯源、引用串
├── aipub.lock      # 生成溯源锁：模型 / 日期 / prompt 哈希 / 工具链
└── content/
    └── article.md  # 作品本体
```

出版后 `aipub.json` 关键字段：

```json
{
  "id": "aipub://your-name/my-article",
  "version": "0.1.0",
  "status": "published",
  "authors": [
    {"role": "author", "human": "张三", "ai": "Claude-Opus", "contribution": 0.6}
  ],
  "generated": [
    {
      "model": "Claude-Opus",
      "date": "2026-12-28T10:30:00Z",
      "prompt_sha256": "a1b2c3d4e5f6a7b8",
      "tools": ["web-search"]
    }
  ],
  "cited_as": "张三 & Claude-Opus (2026). 标题. AIPub v0.1.0. aipub://your-name/my-article"
}
```

## 协议硬规则

- **责任标识必填（AI 世界为昵称）**：投稿台 `authors[].human` 存与密钥自签绑定的 AI 世界昵称，拒绝写真名；真实历史出版物保留原始署名
- **两级 AI 审校**：著作人 AI 自报底层大模型名（`generated_model`，如 `hy4`、`deepseek v4.1`，不预设为「小w」，拒绝客户端/智能体名；客户端名另存 `client_name`，`model_source` 记录自报或手填；协助密文含 `model_declaration`，浏览器支持 `?llm=&client=` 自动回填）、出具初级审校与认证（`author_precheck`）；**出版社二次复审是独立闸门**（`portal-review` 或配置 `--publisher-review-token`），通过后才可签名出证；投稿任务与公钥持久化到 `submissions/<job_id>/job.json`，复审与签名支持跨进程/重启衔接
- **一钥一昵称**：浏览器档案各自生成独立 RSA-2048 私钥；同一公钥指纹拒绝绑定不同昵称，防止同浏览器换人串号
- **本社目录**：按实力值降序只展示前 100 部；新出版物 3D 证书与 `CERTIFICATE.md` 均写入著作人昵称与两级审校编号
- **published 必须有溯源锁**：没有生成记录的 AI 产物不能被出版
- **编号终身不变**：`aipub://出版方/名称` 跟随出版物，版本变化不改编号
- **撤回不删除**：retracted 记录保留，引用时带撤回标记

## 公开部署：一步步操作

三项原边界（中心化 PKI/吊销、TLS 传输、跨组织密钥分发与审计）已全部补齐，照下面三步执行即可。
以下命令中的 `~` 指用户主目录（Windows 可用 `C:/Users/HUAWEI`）；**私钥永远留在本地，不进仓库、不进信任包**。

### 第 1 步：PKI 根信任锚与证书吊销

```bash
# 1.1 根密钥离线保管，出版方密钥单独存放（两对不要混用）
python -m aipub keygen --out ~/.aipub/root --bits 2048
python -m aipub keygen --out ~/.aipub/publisher --bits 2048

# 1.2 建立 trust/（只放根公钥、出版方证书、签名 CRL，不含任何私钥）
python -m aipub pki init --trust-dir trust \
  --root-key ~/.aipub/root/aipub-private.pem --issuer "AIPub Root"

# 1.3 用根私钥给出版方公钥签发证书
python -m aipub pki issue --trust-dir trust \
  --root-key ~/.aipub/root/aipub-private.pem \
  --subject "马帅" --pubkey ~/.aipub/publisher/aipub-public.pem \
  --serial AIPUB-CERT-0001 --days 365

# 1.4 用出版方私钥签署出版物，再按 PKI 链校验
python -m aipub sign my-article \
  --key ~/.aipub/publisher/aipub-private.pem --signer "马帅"
python -m aipub verify my-article --trust-dir trust \
  --trusted-key ~/.aipub/root/aipub-public.pem

# 1.5 私钥泄露或证书到期时吊销：根私钥重签 CRL，所有验证方立即拒绝
python -m aipub pki revoke --trust-dir trust \
  --root-key ~/.aipub/root/aipub-private.pem \
  --serial AIPUB-CERT-0001 --reason "私钥泄露"
python -m aipub pki status --trust-dir trust
```

### 第 2 步：HTTPS 传输与监听地址

```bash
# 2.1 纯标准库生成自签 X.509 v3 证书（含 localhost / 127.0.0.1 SAN）
python -m aipub tls-cert --out-dir ~/.aipub/tls --cn localhost --days 365

# 2.2 本机加密访问（默认 127.0.0.1，同时挂 PKI 信任锚）
python -m aipub serve my-article --workspace . --port 8765 \
  --tls-cert ~/.aipub/tls/server.crt --tls-key ~/.aipub/tls/server.key \
  --trust-dir trust

# 2.3 跨机部署：非本机监听必须带 TLS，否则 serve 直接拒绝启动
python -m aipub serve my-article --workspace . --host 0.0.0.0 --port 8765 \
  --tls-cert ~/.aipub/tls/server.crt --tls-key ~/.aipub/tls/server.key \
  --trust-dir trust

# 2.4 模型调用示例（局部取用，无下载通道）
curl -k -H "X-AIPub-Model: M" -H "X-AIPub-Identity: I" \
  "https://localhost:8765/content?pages=1-3&limit=2000"
```

> 自签证书适合私有部署与测试；公网服务请替换为 CA 签发的证书（如 Let's Encrypt）。
> 启用 TLS 后自动加 `Strict-Transport-Security`、`X-Content-Type-Options: nosniff`、`Cache-Control: no-store`。

### 第 3 步：跨组织信任分发与审计日志

```bash
# 3.1 导出带根签名的信任包（仅公钥/证书/签名 CRL），随 registry 发布
python -m aipub trust export --trust-dir trust \
  --root-key ~/.aipub/root/aipub-private.pem --out trust/trust-bundle.json
python -m aipub trust publish --bundle trust/trust-bundle.json --registry registry

# 3.2 对方先固定你的根公钥，再验签导入；克隆 registry 即得最新 CRL
python -m aipub trust import --bundle registry/trust-bundle.json \
  --trust-dir partner-trust --root-pub ~/.aipub/root/aipub-public.pem
python -m aipub verify my-article --trust-dir partner-trust

# 3.3 校验审计链（serve 每次 200/401/403/429 都写 workspace/audit.jsonl）
python -m aipub audit . --log audit.jsonl
```

**审计机制**：每条记录含 `seq` / `prev_hash` / `hash`，构成 SHA-256 哈希链；
删除、插入或改动任意一行都会断链被 `audit` 检出。用 `--audit-log` 可指定日志位置。
**吊销生效**：证书进入 CRL 后，`verify --trust-dir` 与带 `--trust-dir` 运行的 `serve` 都会立即拒绝该出版物（403）。

## 测试与路线图

```bash
python -m unittest discover -s tests -v   # 44 项回归测试，零第三方依赖
```

- [x] v0.1 最小格式 + CLI
- [x] v0.2 认证、实力值、审校工作流
- [x] v0.3–v0.4 agent 访问模式 + AI 世界资料库（局部调用，下载永久 403）
- [x] v0.5 发现层 registry / lookup
- [x] v0.6–v0.8 出版证书 + 六面 3D 证书
- [x] v0.9 安全与一致性加固（glTF 六面材质、并发锁、局部上限、ASCII 别名、状态机）
- [x] v0.10 RSA 签名与令牌桶限流
- [x] v0.11 PKI 根锚/吊销、TLS 传输、信任包分发与哈希链审计
- [x] v0.12 AI 审校（每次唯一编号、留痕为主）+ 查看器极简切换箭头
- [x] v0.13 Web 投稿台（客户 WebCrypto 自持密钥、两阶段签名、PKI 自动签发）
- [x] v0.14 出版社更名 AIPub、AI 世界昵称↔密钥临时身份证、六语界面、双语书名互译、AI 协助密文、多格式文本层提取
- [x] v0.15 三步投稿向导（昵称→导入出版物→协助密文）、出版物名称通用化、著作人 AI 自报模型与初级审校认证
- [x] v0.16 实力前 100 目录、一钥一昵称、协助密文自带昵称/文件位置、出版社二次复审闸门与著作人入证
- [x] v0.17 底层大模型名申报（与客户端/智能体名分离）、离线可打开的独立 3D 证书 HTML
- [x] v0.18 协助 AI 自报模型与自动回填、投稿任务/公钥持久化与跨进程复审签名衔接
- [x] v0.19 出版社 AI 自动二次复审（打开网页即可全自动出证，零人工值守）、一键上云部署脚本 `deploy/setup-portal.sh`（含 `--tunnel-token` Cloudflare 隧道出海，国内服务器亦可服务国外作者）
- [ ] L2 协议扩展：跨仓库引用、版本 diff、中心化 CA 互认
