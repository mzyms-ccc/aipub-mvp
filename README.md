# AIPub — AI 时代出版协议

> 给 AI 产物一个"出版"动作：编号、版本、人机署名、生成溯源、标准引用。
> 没有实体出版物，出版物存在于 AI 世界中——没有文件，就没有盗版。

完整协议定义见 [SPEC.md](./SPEC.md)。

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
| `verify [目录] [--trusted-key PUB.pem]` | 完整性校验（字段 / id 一致性 / 溯源锁 / 引用串 / 非对称签名） |
| `keygen [--out 目录] [--bits 2048]` | 生成出版方 RSA 密钥对（私钥保密、公钥公开） |
| `sign [目录] --key PRIV.pem --signer 姓名` | 用私钥给清单签名（防篡改与归属证明） |
| `index [目录]` | 列出目录下所有出版物 |
| `certify [目录] --model M --identity I` | 给模型身份签发访问认证（出版方动作） |
| `review [目录] --editor E [--note N] [--reject]` | 真人审校（approved→reviewed / rejected→留 draft） |
| `review-list [目录]` | 审校历史 |
| `sync [目录] [--registry R]` | 注册出版物到中心化 registry（发现层） |
| `lookup <编号> [--registry R]` | AI 端按编号查 registry（本地不在线也能查） |
| `certificate [目录]` | 出版证书（交付著作人的出版凭证，publish 自动生成） |
| `cert3d [目录]` | 3D 出版证书（六面 glTF/GLB + 等轴测 PNG，真实数学字体字形 + 内容驱动图案，AI 可读底层） |
| `call [目录] --model M --identity I` | 模型调用出版物（须先认证；每身份首次调用计 1 实力值） |
| `rank [目录]` | 按实力值排名列出出版物 |
| `register-identity --model M --owner O [--alias A]` | 登记模型身份与 ASCII 别名到注册表（身份识别） |
| `serve [目录] [--port N]` | 启动 agent 访问模式（出版物作为可查询知识节点） |

**agent 模式接口**：`/content?pages=10-15&limit=8000`（局部取用，单次上限 8000 字符）、
`/search?q=`（检索）、`/download`（**永久 403**——AI 世界不提供下载通道）。
二进制原件永不进入 AI 世界，只有文本层可被查询。
按 `(model, identity)` 令牌桶限流（默认容量 60、回填 1/秒，超限 429 + `Retry-After`；
可用 `AIPUB_RATE_CAPACITY` / `AIPUB_RATE_REFILL` 调整）。

**非对称签名**：`aipub keygen` → `aipub sign [目录] --key aipub-private.pem --signer 姓名`
→ `aipub verify [目录] --trusted-key aipub-public.pem`。
签名覆盖出版事实字段（排除运行态 `power`/`called_by`），任何清单内容变更都会使旧签名失效；
纯标准库 RSA-2048 + SHA-256（PKCS#1 v1.5），零第三方依赖。

**3D 证书浏览器查看**：`python -m http.server 8123` 后打开 `cert-viewer.html`（固定正方体，拖动旋转、切换证书；不做缩放变形）。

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

- **human 必填**：AI 产物必须有真人责任主体，AI 不能独立署名
- **published 必须有溯源锁**：没有生成记录的 AI 产物不能被出版
- **编号终身不变**：`aipub://出版方/名称` 跟随出版物，版本变化不改编号
- **撤回不删除**：retracted 记录保留，引用时带撤回标记

## v0.1 边界

不做平台、不做网页、不做账号系统、不做审校流程 UI、不做 agent 查询后端（只留协议位）。
协议跑通了，平台是水到渠成的事。

## 测试与路线图

```bash
python -m unittest discover -s tests -v   # 11 项回归测试，零第三方依赖
```

- [x] v0.1 最小格式 + CLI
- [x] v0.2 认证、实力值、真人审校
- [x] v0.3–v0.4 agent 访问模式 + AI 世界资料库（局部调用，下载永久 403）
- [x] v0.5 发现层 registry / lookup
- [x] v0.6–v0.8 出版证书 + 六面 3D 证书
- [x] v0.9 安全与一致性加固（glTF 六面材质、并发锁、局部上限、ASCII 别名、状态机、回归测试）
- [ ] L2 协议扩展：跨仓库引用、签名身份、速率限制
