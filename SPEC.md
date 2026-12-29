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

## 12. Agent 访问模式（v0.3 实现）

出版物作为**可查询知识节点**运行，而不是分发文件：

- `aipub serve <出版物目录>` 启动本地查询服务
- 读者（模型）"读一本书" = "向这本书提问"：`/content` 取全文，`/search?q=` 检索
- **内容只通过查询接口流向"已注册 + 已认证"的模型身份**——没有文件，就没有盗版：访问权而非副本

三道闸门（按序）：

| 闸门 | 检查 | 结果 |
|---|---|---|
| 身份识别 | `X-AIPub-Model` + `X-AIPub-Identity` 头 | 缺失 → 401 |
| 注册表 | 模型已在 `identities.json` 登记（属主真人） | 未登记 → 401 |
| 认证 | 该身份已获本出版物认证（§11） | 未认证 → 403 |

通过闸门的首次调用计入实力值（§11 防膨胀规则同样生效）。

身份注册表（`identities.json`）：模型提供方登记身份（模型名 + 属主），调用必须携带——
这就是"获取合规出版物的模型个人都需要带身份识别"的落地形态。

**实测边界（v0.3 真实出版物验证发现）**：HTTP 头按规范只能携带 latin-1 字符，
中文模型名/身份串无法直接作为 `X-AIPub-*` 头值。
协议口径：注册表可存任意 Unicode，但**调用头中的 model/identity 必须 ASCII 安全**——
非 ASCII 身份在调用时须使用其 ASCII 别名（如"小w"→"XiaoW"），注册表记录别名映射。
**已落地（v0.9）**：注册表 schema 固化 `ascii_alias`（`register-identity --alias` 可显式指定，
非 ASCII 模型名自动生成确定性别名）与可选 `identities` 身份白名单；
`serve` 的注册表闸门同时接受 model 与 ascii_alias，白名单非空时强校验调用身份归属，
并支持按 model+alias 查表。

## 13. AI 世界原则：资料库模式（v0.4 设计）

**出版物是 AI 世界的资料库，不是文件分发。** 三个推论：

1. **只提供查询接口，不提供下载通道**：`/download` 永久 403——
   "出版物只能被查询（/content、/search），不能被推送到现实世界。
   要引用请用 cited_as 引用串。" 读者引用出版物，引用的是编号与引用串，不是副本。
2. **调用的是局部，不是全文**：`/content?pages=10-15` 按页段精确取用——
   模型按需取片段，不吞全文。这是"直接调用出版物中的一部分内容"的协议形态。
   **已加固（v0.9）**：支持 `pages=10-`（从 10 页到末尾）、`offset`、`limit`；
   单次响应硬上限 `MAX_CONTENT_CHARS = 8000`，超出返回 `truncated: true` 与分段提示，
   杜绝借 `/content` 无参数一次性拖走全文。
3. **文本层与二进制分离**：serve 只向认证身份提供**文本层**
   （提取后的可检索文本）；二进制原件（PDF 等）永不进入 AI 世界。

**超过 100 MB 的原件怎么办**（GitHub 单文件限制只是表象，本质是设计原则）：
原件留在出版方本地，AI 世界调用的是它的文本层——
文本层入库可检索，二进制不入库不入 AI 世界。
大文件不是问题，"能被下载"才是问题——资料库模式让大文件天然合规。

---

## 14. AI 审校工作流（v0.2 引入，v0.12 改为 AI 审校）

**AI 出版社的审校由 AI 执行，每次审核分配唯一编号**，重点是可追溯留痕，不套用实体出版社的严苛门禁。

```
draft ──review(approved)──▶ reviewed ──publish──▶ published
reviewed / published 追加审校 → 只留痕，不改变状态
retracted → 禁止审校
```

- `aipub review <目录> [--note 意见] [--reject]`：AI 审校
  - 不传 `--editor` 自动分配 `AI-REV-YYYYMMDDHHMMSS-XXXX`（每次不同）；也可显式指定编号
  - 记录含 `editor`（审校编号）、`kind: "ai"`、`reviewer`（默认「小w」）、`date`、`note`、`decision`
  - approved 且当前为 draft → status=reviewed；其余状态保持原状
  - rejected → 仅留痕，不降级已出版版本
- `aipub review-list <目录>`：审校历史（编号、时间、通过/驳回、意见）
- 规则：**仅 retracted 禁止审校**；旧真人 `editor` 记录兼容；每次审校留痕
- 出版建议：reviewed 状态出版是推荐路径；draft 直接出版仍允许，但会显示未经审校

---

## 15. 发现层与内容分发（v0.5 设计）

**问题**：出版物在本地，远程 AI 怎么知道内容？本地不在线怎么办？

**分层解法**——AI 世界的资料库 = 中心化 registry + 本地节点：

| 层 | 位置 | 内容 | 在线要求 |
|---|---|---|---|
| 发现层 registry | 中心化（GitHub 仓库内 registry/registry.json） | 元数据：编号、版本、状态、实力值、文本层文件清单 | 无——任何 AI 可查 |
| 内容层 | 中心化（registry 仓库内） | 文本层（提取后的可检索 markdown） | 无——克隆仓库即得 |
| 原件层 | 本地 | 二进制原件（PDF） | 本地持有，AI 世界不可得（设计如此） |
| 运行层 | 本地 serve | 增量更新、agent 模式 | 在线才有（增量/实时性才需要） |

- `aipub sync`：出版后把元数据注册到 registry（文本层文件清单随注册）
- `aipub lookup <编号>`：AI 端按编号查——有什么书、版本、引用串、文本层在哪
- **本地不在线时**：AI 克隆 registry 仓库 → 元数据 + 文本层完整可查；
  拿不到的只有二进制原件和实时增量——这两样按协议本就不进 AI 世界
- registry 推送中心化后，编号成为跨机器的发现句柄：
  任何 AI 拿到 `aipub://x/y` 都能查 registry 找到它

---

## 16. 出版证书（v0.6 设计，v0.7 赛博朋克化）

**著作人交付物**：出版成功自动生成 `CERTIFICATE.md`——"这本书被正式出版"的凭证，
实体出版社给作者证书（含知识产权）在 AI 世界的对应物。

证书 = **知识产权凭证 + 访问钥匙**：

- **知识产权**：权属声明（真人责任主体出版 + 授权协议）、人机协作署名（真人责任主体 +
  AI 合著者及贡献占比）、生成溯源（模型/日期/prompt 指纹）、溯源入锁不可篡改声明
- **访问钥匙**：发现句柄（永久编号）、registry 查找方式、内容速览（abstract）、
  AI 端调用方式（局部取用/检索/下载禁令）——**持有证书即可找到出版物、知道大致内容**
- 赛博朋克视觉：ASCII 横幅、终端框线、指纹（manifest SHA-256 前 16 位）
- **3D 视觉**：证书顶部嵌入 3D 渲染视觉（`certificate-3d.png`，全息卡质感，v0.9 已由纯标准库
  等轴测渲染落地，与 `certificate-3d.gltf/.glb` 同步生成）——
  现实世界的证书是平面的纸，AI 世界的证书是立体的（协议对"AI 世界"的直接表达）
- `aipub publish` 成功后证书自动生成；`aipub certificate` 随时重新打印
- 证书是著作人向第三方证明"我的作品被 AIPub 正式出版"的交付物；
  引用本出版物请用证书上的引用串

---

## 17. 3D 出版证书（v0.8 设计）

**AI 世界的证书是 3D 的**（现实世界的证书是平面的纸）——
通用可复用机制：出版流程走完后，`aipub cert3d` 直接产出独一无二的 3D 证书发给著作人。

**六面证书**（六个面各承载出版物一个维度，合成完整证书）：

| 面 | 内容 | 数学符号 |
|---|---|---|
| 正面（著作人收到的展示面） | 编号 + 内容指纹 | ∮ contour |
| 背面 | 标题 + 类型 | ∑ sigma |
| 左面 | 人机署名 | ∫ integral |
| 右面 | 生成溯源 + 把关记录 | ∇ nabla |
| 顶面 | 引用串 + 访问钥匙 | ⊗ tensor |
| 底面 | 实力值 + 认证模型 | ∞ infinity |

**数学才是一切的王座**：六面纹理 = 数学符号（**直接使用系统字体真实字形**：
∮ 闭合路径积分、∑ 求和、∫ 积分、∇ 倒三角、⊗ 张量积、∞ 无穷）
+ 内容哈希参数化的数学图形（分形深度 / 螺旋圈数 / 网格密度 / 种子）——
**出版物内容不同 → 哈希不同 → 图案不同**，每本证书独一无二。
字形经 ctypes + GDI 1024px 超采样光栅化 + 包围盒自动居中 + 完整 4×4 盒式降采样
（16 点覆盖 4× 缩小区域，并收紧低覆盖度雾化边缘）+ Semibold 字重，
保留字体的原生笔形与锐利抗锯齿（彻底消除手绘近似、像素台阶与降采样发虚）；
按符号择优选字体（∇ 用 Arial Unicode MS 以保留三个真尖角，其余用 Segoe UI Symbol）。
面纹理 300×300 与查看器 .face 严格 1:1（无 CSS 放大插值）；
面内网格取 280px 内框的整数约数均分（每格严格正方形、边缘格与内部格等宽）；
查看器为固定边长正方体，仅支持旋转、不做缩放或拉伸，3600px 透视近似正交。
非 Windows 或字体不可用时降级到内置亚像素距离场矢量笔画。全程纯标准库零依赖。
glTF 六个 primitive 各自绑定独立材质与纹理（v0.9 修复六面共用首张纹理的缺陷），
POSITION accessor 带规范必需的 min/max。

**AI 通道**：glTF JSON 的 `extras.publication` 内嵌出版物完整记录——
AI 直接读模型文件即可识别出版物内容（标题/编号/署名/引用），然后按协议去查找与调用。

**交付**：著作人收到展示的正面；持 3D 查看器（浏览器/Blender/系统查看器）可下载
`certificate-3d.gltf` 全方位旋转查看六个面。

---

---

## 18. v0.9 安全与一致性加固（2026-12-28）

| 层 | 修补的漏洞 | 落地方式 |
|---|---|---|
| glTF | 六面 primitive 未绑定各自材质，真实 3D 查看器里六面会显示同一张纹理 | 6 组 indices accessor + 6 primitive / 6 material，POSITION 补 min/max |
| serve | 并发首次调用写清单竞态，实力值可错算 | 全局锁 + 原子写（write_json：tmp → os.replace） |
| serve | `/content` 无参数可拖走全文，违背「调用局部不是全文」 | 单次 8000 字符上限 + `truncated` + `offset`/`limit` + `pages=10-` |
| 身份 | 中文模型名无法进 HTTP 头；identity 无归属校验 | `ascii_alias` 固化 + 可选 `identities` 白名单强校验 |
| 状态机 | retracted 仍可出版/认证/调用/同步 | 全链路守卫；registry 撤回标记传播（不删除） |
| 清单 | 数组字段类型错误导致崩溃；contribution 越界未校验 | validate 严格类型 / 范围 / ID 校验 |
| 证书 | CERTIFICATE.md 引用不存在的 `certificate-3d.png` | 纯标准库等轴测渲染生成 PNG，与 glTF/GLB 同步产出 |
| 复现 | 无回归测试 | `tests/test_aipub.py`（11 项 unittest，零依赖） |

**边界已在 v0.10 补齐**：见 §19 非对称签名与速率限制。

---

## 19. v0.10 非对称签名与速率限制（2026-12-28）

认证与身份原本只是本地清单/注册表级信任链，无法证明清单未被篡改、也无法确认归属。
v0.10 用纯标准库补齐两条安全边界：

| 机制 | 设计 | 命令 / 配置 |
|---|---|---|
| 非对称签名 | RSA-2048 + SHA-256（PKCS#1 v1.5），私钥留存出版方本地、公钥随清单公开；`signatures` 内嵌 signer / public_key / signature / fingerprint / signed_at | `aipub keygen` → `aipub sign [目录] --key aipub-private.pem --signer 姓名` → `aipub verify [目录] --trusted-key aipub-public.pem` |
| 签名范围 | 覆盖出版事实字段，排除运行态 `power` / `called_by` / `signatures`；合法 agent 调用不会使签名失效，篡改标题/署名/引用/认证/审校即检出 | 规范化 JSON（sort_keys, 无空白）；`--trusted-key` 作信任锚 |
| 签名失效 | 任何非 sign 命令改动清单（publish/certify/call/review）自动移除旧签名并提示重签 | `_write_manifest` 统一守卫 |
| 速率限制 | 按 `(model, identity)` 令牌桶，防单身份高频刷取内容；超限返回 429 + `Retry-After` | `AIPUB_RATE_CAPACITY`（默认 60）、`AIPUB_RATE_REFILL`（默认 1/秒） |

**v0.11 已补齐剩余三项边界**：见 §20。

---

## 20. v0.11 公开部署安全边界（2026-12-28）

| 原边界 | 落地模块 | 机制 |
|---|---|---|
| 无中心化 PKI / 证书吊销 | `aipub/pki.py` | 根信任锚 `trust/root.json`（根公钥自签）→ 根私钥签发出版方证书 `trust/certs/<serial>.json`（含有效期、签发者指纹、根签名）→ 吊销列表 `trust/revoked.json`（根私钥重签）。`verify --trust-dir` 与 `serve --trust-dir` 实时校验签发链、有效期与吊销状态，命中 CRL 立即 403 |
| serve 仅绑定 127.0.0.1 无 TLS | `aipub/tls.py`、`serve.py` | 纯标准库 DER 编码自签 X.509 v3（SAN + BasicConstraints + KeyUsage，复用 RSA-2048/SHA-256）；`serve --host/--tls-cert/--tls-key` 启用 TLS 1.2+；**非 loopback 监听未带 TLS 直接拒绝启动**；补 HSTS / nosniff / no-store / no-referrer 安全头 |
| 无跨组织密钥分发与审计日志 | `pki.export_bundle/import_bundle`、`aipub/audit.py` | 信任包（`aipub-trust-bundle/1`）仅含公钥、证书与签名 CRL，带内容哈希与根签名，可随 registry 发布；接收方用本地固定的根公钥验签导入。审计日志 `audit.jsonl` append-only，每条含 `seq/prev_hash/hash` 构成 SHA-256 哈希链，记录所有 200/401/403/429 响应，`audit` 命令校验断链与篡改 |

**信任模型**：根私钥离线保管，永不出本地；跨组织传递的只有公钥材料与签名吊销列表。
自签证书适用于私有部署；公网部署应替换为 CA 证书并另行建立 CA 互认。

**查看器**：`cert-viewer.html` 去掉全部常驻文字提示（仅纯立方体 + 右下角两个极简半透明箭头），
支持 `←` / `→` 循环切换并同步 `?cert=名称`；立方体固定，无滚轮缩放/拉伸。

## 21. v0.13 Web 投稿台与自持密钥（2026-12-28）

| 维度 | 机制 |
|---|---|
| 客户自持密钥 | 浏览器 WebCrypto 生成 RSA-2048（RSASSA-PKCS1-v1_5 / SHA-256），私钥仅存浏览器 localStorage，可下载 PKCS#8 备份与导入；服务器只收 SPKI 公钥（`sign.parse_public_key` 兼容 PKCS#1 与 SPKI） |
| 两阶段签名 | `POST /api/submit` → 服务端 `publish` + AI 审校并回传规范化待签载荷 `canonical` 与指纹 → 浏览器本地签名 → `POST /api/sign` 验签 → 根私钥 `pki_issue` 自动签发出版方证书 → `verify_publication` + `verify_manifest` → `cert3d` → `sync` → 归档 |
| 不可伪造 | 签名覆盖出版事实，服务器无客户私钥，无法冒用署名或篡改清单；客户端签名验不过直接 400 |
| 边界 | 正文 ≤2MB、slug 白名单、目标目录已存在则拒绝、非 loopback 必须 TLS、令牌桶限流、审计哈希链、`/download` 永久 403 |

协议跑通了，平台是水到渠成的事。下一步候选：跨仓库引用、版本 diff、中心化 CA 互认（L2 协议扩展）。

## 22. v0.14 AI 世界身份与投稿台治理（2026-12-29）

**出版社更名**：出版社名与默认命名空间统一为 `AIPub`（`aipub://AIPub/<slug>`），根锚 issuer 为 `AIPub Root`。
**根锚指纹** = 根**公钥** PEM 的 SHA-256 全文（页面显示前 16 位），用于验证根签发的出版方证书；离线根私钥 `C:/Users/HUAWEI/.aipub/root-private.pem` 永不上传、不进仓库、不进信任包。

### 22.1 AI 世界临时身份证（`aipub/identity.py`）

AI 世界没有真名，只有「客户端下载并持有的那把密钥」。身份卡格式 `aipub-identity/1`：

| 字段 | 作用 |
|---|---|
| `nickname` | AI 世界昵称（2–48 个非空白字符，不含空格与 `/ \ < >`） |
| `public_key` / `key_fingerprint` | SPKI 公钥与 `SHA-256(pub_pem.strip())[:16]` |
| `nonce` / `created_at` / `expires_at` | 一次性随机数与 30 天有效期 |
| `signature` | 客户端用自己私钥对规范化卡片体的 RSA-2048/SHA-256 签名 |

服务端 `POST /api/submit` 校验身份卡自签名、指纹、有效期、公钥一致性，并用 `card_fingerprint` 防重放；
随后强制 `signer = authors[0].human = PKI 证书 subject = nickname`，清单内嵌 `identity` 摘要并纳入签名范围。
**服务端只验签、不代签、不写真名**；指纹 ≠ 私钥，页面明确区分「公钥指纹」与「下载私钥备份」。

### 22.2 多语言、双语名称与 AI 协助密文

- 界面支持联合国六种官方语言：中文 / English / Français / Русский / Español / العربية（阿拉伯语自动 RTL），文案由 `I18N` 字典统一驱动。
- 出版物名称与英文名称双向自动互译：本地术语词典即时翻译 → 未覆盖时可选在线翻译回退 → 仍失败则如实提示手填，不伪造译文。
- `AIPUB-ASSIST-1:<base64url>` 协助密文：一键复制给具备浏览器/文件工具的 AI 模型，内含完整投稿 SOP、API 契约与「不写真名、不索取私钥、审校写缺口」规则。**诚实边界**：这是编码指令而非加密，不含任何私钥。

### 22.3 多格式文本层与更广出版物类型

- `aipub/extract.py` 纯标准库提取文本层：文本/结构化数据（csv→Markdown 表格、json/yaml/xml/html）、代码、办公与出版文档（docx / epub / odt / pptx / xlsx）、基础 PDF 文本流；扫描版/复杂 CID 字体如实告警，不伪称全文入库。
- 图片与音视频原件留本地浏览器，只登记作品描述与源格式；`PUBLICATION_TYPES` 扩至 19 类（新增 manual / notes / collection / slide / map / audio / video / image / letter / course / whitepaper / poem / diary），补齐 CSL-JSON 映射。
- 原件不上传、不入库，正文 ≤2MB，仍遵守「AI 世界只能查询与局部调用、`/download` 永久 403」。

## 23. v0.15 三步投稿与两级 AI 审校（2026-12-29）

**称谓通用化**：出版物不限于图书，表单统一称「出版物名称 / 英文名称」，类型覆盖 19 类；`catalog` 称「本社在版出版物」。

**三步申请流程**（页面顺序即操作顺序）：
1. **填自己的昵称**：自签 `aipub-identity/1` 临时身份证，昵称 ↔ 公钥指纹绑定；密钥管理折叠收起。
2. **导入出版物**：选择或拖入文件，自动提取文本层、预填名称与类型；元数据（含著作人 AI 模型与初级审校认证）折叠供 AI 或作者补全。
3. **复制协助密文给你的 AI**：`AIPUB-ASSIST-1` 载荷内嵌当前语言、已绑定身份卡（公开自签，不含私钥）、已导入文件信息、两级审校规则与完整 API 契约；其余步骤由著作人的 AI 自动完成。

**著作人 AI 模型自拟**：`generated_model` 必填且**不预设为「小w」**，不得由出版社代填；写入 `authors[0].ai` 与 `aipub.lock` 生成溯源。

**两级 AI 审校**：
- **初级审校与认证（著作人 AI）**：`POST /api/submit` 必传 `precheck = {model, note, gaps, certified:true}`，`model` 须与 `generated_model` 一致；服务端核验后写入清单 `author_precheck` 与 `reviews[]` 第一条（`kind: "author_ai"`, `stage: "primary"`, `reviewer: model`, 唯一 `AI-REV-...` 编号）。
- **出版社二次复审（独立闸门）**：`POST /api/submit` 只落初级审校，状态为 `awaiting_publisher_review`；出版社用本地 `python -m aipub portal-review <job_id> [--note ...] [--gaps ...] [--reject]` 或配置 `--publisher-review-token` 后经 `/api/publisher-review` 写入 `reviews[]` 第二条（`kind: "ai"`, `stage: "publisher_review"`, `reviewer: "AIPub AI"`，独立编号），状态变为 `awaiting_signature` 才允许签名出证。复审默认为形式与元数据核验（非内容同行评议），意见中明确标注范围。
- 两级意见均纳入签名范围；缺口如实留痕，不做橡皮图章。

## 24. v0.16 目录上限、密钥隔离与交接补强（2026-12-29）

- **本社出版物目录**：`/api/config` 的 `catalog` 按 `power` 降序取前 100（`CATALOG_TOP=100`），同时返回 `total_catalog`；页面展示实力值徽章与「按实力值排序，仅展示前 100 部」。`cert-viewer.html` 从 `/api/config` 动态纳入新证书，支持 `?cert=<slug>` 与 `?cert=<标题>`。
- **密钥隔离与一钥一昵称**：浏览器按站点+浏览器档案自动生成 RSA-2048 私钥（不同设备/浏览器/无痕窗口各自独立）；后端按 `key_fingerprint` 追溯既有身份卡与出版方证书，拒绝同一密钥绑定第二个昵称，换人须先「重置密钥」。
- **协助密文 handoff-3**：`AIPUB-ASSIST-1` 载荷内嵌已填 `nickname`、`identity_card`、`publication.file_path`（浏览器提供或用户手填的绝对路径）与已填表单字段及正文摘录；仍**绝不含私钥**。跨浏览器时须由用户导入私钥/身份卡或在本人浏览器完成绑定与签名。
- **著作人入证**：`CERTIFICATE.md` 在 `cert3d` 出证时重渲染（不再停留在 `publish` 初审前的旧版），写入 AI 世界昵称、身份卡指纹与两级审校编号；glTF `extras` 增补 `author` / `identity` / `reviews`。

## 25. v0.17 底层大模型名申报与离线 3D 证书（2026-12-29）

- **底层大模型名 ≠ 客户端/智能体名**：表单必填 `generated_model` 改为「底层大模型名」（如 `hy4`、`deepseek v4.1`，多个用 `、` / `,` / `+` 并列，写入 `authors[0].ai` 与 `aipub.lock` 生成溯源）；客户端/智能体名（如「星辰超级智能体」、WorkBuddy）另填可选 `client_name` 并写入清单 `client_name`。服务端 `normalize_model_name()` 对 `智能体|助手|客户端|工作台|工作区|agent|bot|client|workbuddy|copilot` 确定性拒绝，防止协助 AI 误把客户端名当作大模型名申报；`precheck.model` 亦须与规范化后的底层大模型名一致。协助密文 mission #5 明确该口径。
- **离线独立 3D 证书网页**：`aipub/cert_html.py` 把六面 PNG 纹理（data URI）与 glTF `extras` 内嵌为单个 HTML，支持 `file://` 双击直开、拖动旋转、← → / 右下角箭头切换，无 `fetch`、无 `127.0.0.1`、无外部依赖。`aipub cert-html <目录|slug> [--out 文件]` 可导出单本或合并多本；出证自动写 `examples/<slug>/CERTIFICATE-3D.html`，并开放 `/api/certificate-html/<slug>` 下载；投稿台交付区与 `cert-viewer.html` 均提供离线网页入口。


## 26. v0.18 协助 AI 自报模型与跨进程复审衔接（2026-12-29）

- **模型自报自动回填**：协助密文升为 `AI-Assistant-Handoff-4`，新增 `model_declaration`（`source: "assisting_ai_self_report"`），mission #2 要求协助 AI 从自身运行时身份自动识别并填报底层大模型名，不得让用户手填；浏览器打开投稿台时可用 `?llm=<底层模型>&client=<客户端名>` 自动回填 `#ai` / `#client`。清单新增 `model_source`（`author_ai_self_report` / `author_manual`）与 `author_precheck.model_source`。诚实边界：投稿台不能远程探测另一端 AI 的底层模型，只能由该 AI 自报或著作人如实手填，服务端仍确定性拒绝客户端/智能体名冒充底层模型。
- **跨进程复审与重启衔接**：`POST /api/submit` 落盘 `submissions/<job_id>/job.json`（含投稿公钥、昵称、slug、根路径、状态），`publisher_review()` / `status()` / `sign()` 统一经 `_get_job()` 从内存或磁盘恢复任务；`_sync_job()` 以磁盘 `aipub.json` 指纹与 `publisher-review.json` 标记（以及清单内 `publisher_review` 记录兜底）对齐，修复 CLI `portal-review` 独立进程写入新清单后在线服务用内存旧指纹比对报 400 的问题，以及服务重启后恢复任务丢失投稿公钥导致 `/api/sign` 被拒的问题。复审标记与任务状态采用临时文件原子替换写入。

## 27. v0.19 出版社 AI 自动复审与公开投稿入口（2026-12-29）

- **出版社 AI 自动二次复审**：`Portal(..., publisher_review_auto=True)`（CLI `--publisher-review-auto`）在 `POST /api/submit` 内直接调用 `publisher_review()`，由服务端按确定性形式规则（身份卡、昵称↔公钥绑定、模型自报、初审认证、正文与元数据）出具独立 `AI-REV-...` 编号与意见，状态直接进入 `awaiting_signature`；浏览器随即用自持私钥签名并 `/api/sign` 完成 PKI、3D 证书与 registry 同步。全程无人工值守，仍保留两级审校编号；性质为形式复审而非内容同行评议，缺口如实写入 `reviews[]`。默认关闭该开关时仍使用本地 `portal-review` / `--publisher-review-token` 闸门。
- **公开投稿入口**：投稿台 `plainURL()` 自动携带 `?lang=` 与 `?llm=` / `?client=` 回填参数；页面提供「复制投稿入口」按钮。协助密文 `AI-Assistant-Handoff-4` 的 mission #7/#8 按 `/api/config.publisher_review_auto` 说明全自动或人工闸门两种口径。
- **一键上云部署**：`deploy/setup-portal.sh` 在 Ubuntu/Debian 云服务器完成拉代码、根私钥一致性与权限校验、Let's Encrypt 或自签 TLS、systemd 常驻服务、限流与防火墙配置，以 `--publisher-review-auto` 启动公开投稿台。诚实边界：自动出证要求服务进程持有根私钥；若根私钥必须绝对离线，则不上云自动出证，改由本机人工通道签发。

## 28. v0.19.1 国内服务器出海通道（2026-12-29）

- `deploy/setup-portal.sh` 新增 `--tunnel-token`：投稿台绑定 `127.0.0.1`，由 `cloudflared` 主动出连 Cloudflare 隧道（`aipub-tunnel.service`），国外作者经 Cloudflare 全球边缘访问 `https://<域名>/`，国内服务器无需开放 80/443/8788 入站端口；Cloudflare 边缘终止 TLS，服务端同钥匙链与根锚校验不变。隧道模式下禁止同时传 `--domain` / `--self-signed`。
- 备选路径：在境外节点用常规 `--domain` 模式部署并传入同一根私钥，保持同一根锚信任链；`HOW-TO-PUBLISH.md` 列出三条路径与取舍（隧道出海 / 海外节点直部署 / 未来双机离线签发）。
