# AIPub 协议 v0.1 — AI 出版物最小格式

> **一句话定位**：给 AI 产物一个"出版"动作——编号、版本、人机署名、生成溯源、标准引用。
> AIPub 不规定内容怎么生成，只规定一份 AI 产物如何被**出版**。

## 1. 为什么需要它

实体出版社的价值从来不是印刷，而是四件事：**把关（编辑）、权威（品牌）、存档（版本）、发行（渠道）**。
AI 让生成成本趋近于零后，这四件事集体失守：内容海量，但不可信、不可引用、不可追溯。

AIPub 的成立点：**任何 AI 产物都可以被"出版"成一份带永久编号的记录**，
经过编辑审校、拿到版本史、被标准引用格式引用。它不替代平台，它先让"出版"这个动作存在。

## 2. 出版物的物理形态

一份出版物 = 一个目录：

```
<slug>/
├── aipub.json      # 出版记录（清单）——协议核心
├── aipub.lock      # 生成溯源锁——出版许可证
└── content/        # 作品本体，任意格式（md / pdf / 代码 / 数据）
```

## 3. aipub.json 字段规范

| 字段 | 必填 | 类型 | 说明 |
|---|---|---|---|
| `format` | ✅ | string | 固定 `"aipub/1"`，协议版本 |
| `id` | ✅ | string | 永久编号 `aipub://<出版方>/<slug>`，**首次出版后不可变** |
| `title` | ✅ | string | 标题 |
| `type` | ✅ | enum | `article` / `book` / `report` / `dataset` / `code` / `artwork` |
| `version` | ✅ | semver | `0.1.0`，每次出版自动 bump |
| `status` | ✅ | enum | `draft` → `reviewed` → `published`（可 `retracted`） |
| `authors` | ✅ | array | 人机协作署名，**human 必填**（真人责任主体） |
| `generated` | ✅ | array | 生成溯源：模型 / 日期 / prompt 哈希 / 工具链 |
| `cited_as` | ✅ | string | 标准引用串，出版时自动生成 |
| `abstract` | — | string | 摘要 |
| `editors` | — | array | 审校人（把关动作的记录） |
| `license` | — | string | 默认建议 CC-by-4.0 |
| `access` | — | object | 访问形态，见 §7 |
| `keywords` | — | array | 关键词 |

## 4. 署名规范（人机协作）

```json
"authors": [
  {"role": "author",  "human": "张三", "ai": "Claude-Opus", "contribution": 0.6},
  {"role": "editor",  "human": "李四", "ai": null}
]
```

三条硬规则：

1. **human 必填**——AI 产物必须有真人责任主体，AI 不能独立署名
2. ai 段可多模型，按实际参与填写
3. `contribution`（贡献占比）可选但建议填写，争议时作为分配依据

## 5. 生成溯源锁 aipub.lock

```json
[
  {
    "model": "Claude-Opus",
    "date": "2026-12-28T10:30:00+00:00",
    "prompt_sha256": "a1b2c3d4e5f6…",
    "tools": ["web-search", "python"]
  }
]
```

- 每次生成一条"收据"：**只存 prompt 哈希，不存 prompt 原文**（隐私 + 体积）
- **status=published 时锁不得为空**——没有溯源记录的 AI 产物不能被出版
- 这是协议与"随便存个文件"的本质区别，也是"AI 世界"准入证

## 6. 编号与引用规范

**永久编号**：`aipub://<出版方>/<slug>`
- 出版方 = 命名空间（GitHub 用户名 / 机构名），slug = 目录名（小写字母/数字/连字符）
- 编号跟随出版物终身，版本变化不改编号

**标准引用串**（`cited_as` 自动生成）：

```
张三 & Claude-Opus (2026). 标题. AIPub v0.2.0. aipub://mzyms/my-work
```

**机器可读引用**：CLI `cite --json` 输出 CSL-JSON，可直接进文献管理器。

## 7. 访问协议 — "存在于 AI 世界"

`access` 字段声明作品的访问形态：

| mode | 含义 | v0.1 状态 |
|---|---|---|
| `file` | 读者获得目录（文件形态） | ✅ 已实现 |
| `agent` | 作品作为可查询知识节点，读者向作品提问 | 🔒 协议位预留 |

**没有文件就没有盗版**——agent 模式下只有访问权，没有副本。这是"无实体出版"的真正含义：
不是营销话术，是防盗版设计的自然结果。

## 8. 状态机

```
draft ──审校──▶ reviewed ──出版──▶ published
                                    │
                                    └─撤回──▶ retracted（记录保留，永不删除）
```

- `publish` 动作：校验 → 溯源入锁 → 版本 bump → 编号盖章 → 生成引用串
- 撤回不删除：retracted 出版物保留全部记录，引用时带撤回标记

## 9. CLI 契约（v0.1）

| 命令 | 作用 |
|---|---|
| `aipub init <名称> [--publisher X]` | 初始化出版物骨架 |
| `aipub publish [目录] [--model M] [--minor/--major]` | 出版当前版本 |
| `aipub cite [目录] [--json]` | 输出引用串 / CSL-JSON |
| `aipub verify [目录]` | 完整性校验报告 |
| `aipub index [目录]` | 列出目录下所有出版物 |

实现约束：**Python 3 标准库，零第三方依赖**（协议工具必须随处可跑）。

## 10. v0.1 明确不做的事

- 不做平台、不做网页、不做账号系统
- 不做审校工作流 UI（editors 字段只记录，不执行流程）
- 不做 agent 模式的实际查询后端（只留协议位）
- 不解决版权法律问题（协议默认建议 CC-by-4.0 + 人机署名，法律真空留给社区演进）

## 11. 认证与实力值（v0.2 设计）

**认证（certification）**：出版物向模型身份签发的访问许可。

- 每个模型身份对每份出版物只需认证一次（出版方动作：`aipub certify`）
- 记录：`model / identity / granted_at / granted_by / note`
- 未认证的模型调用出版物 → 拒绝（exit=1）

**调用（call）**：认证模型调用出版物。

- 首次调用：实力值 +1，并记录调用身份（`called_by`）
- **同一身份对同一出版物只贡献一次实力值**——重复调用不膨胀（防刷）

**实力值（power）**：= 不同调用身份的计数。排名 = 实力值降序（`aipub rank`）。

- 诚实口径：实力值衡量**使用热度**（类比下载量），不是质量分；质量信号仍是 editorial review（status=reviewed + editors）。两个信号分开，别让热度冒充质量。
- 冷启动问题：认证由出版方签发，新出版物需出版方主动 onboarding → v0.2 可选"已验证身份自动认证"

**身份识别（identity）**：v0.1 为自由文本身份串；v0.3 接入身份注册表（模型提供方注册，调用必须携带）。

**防盗版语义**：认证链 = 真实性证明。无认证的访问（盗版副本）没有身份链、没有实力值、引用体系不接纳它。
注意：该机制只在 agent 访问模式下真正生效（文件模式天然可复制，如开源代码——这是设计取舍，不是缺陷）。

---

协议跑通了，平台是水到渠成的事。下一步候选：GitHub 开源仓库 + 审校流程（L2 协议扩展）。
