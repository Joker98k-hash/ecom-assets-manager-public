# 实施基线（索引）

技术实施方案基准：`电商素材管理_AI落地执行方案.md`（V1.0）。本文件只记录实际落地后的关键偏差与入口，
避免维护第二份会漂移的方案副本。

## 实际落地与方案的对应

| 方案章节 | 落地情况 |
|---|---|
| §1 技术选型 | FastAPI/Pydantic v2/SQLAlchemy 2.x/Alembic/SQLite、React+TS+Vite、TanStack Query/Virtual、Pytest/Vitest/Playwright、uv/npm 锁文件；单 worker 本地服务 |
| §2 目录与数据目录 | 按目标结构落地（backend/app/{api,domain,infra,worker,cli,db}、frontend/src、docs、scripts）；数据目录 `db/originals/thumbnails/tmp/exports/backups/logs` |
| §3 DB | 初始迁移 `0001_initial` 执行与根 schema.sql 语句级一致的 DDL（含触发器/部分索引），模型只映射不建表；连接 PRAGMA 与 WAL |
| §4 图片存储 | 内容寻址去重、原图不转码、EXIF 显示方向、缩略图 640 WebP、staging→原子落盘、引用保护 |
| §5 导入引擎 | 文件/剪贴板/表格编辑/WPS 共用归一化-校验-预览-提交；insert_only/upsert、错误/冲突/幂等 |
| §6 API/预演提交 | `/api/v1` 统一 envelope、revision、operation plan（15 分钟 TTL）、Idempotency-Key、稳定错误码 |
| §7 前端 | 四项独立筛选、SKU·名称同框、真实比例网格、普通/A+ 独立布局、settings/view_defaults 单一来源 |
| §8 导出/备份 | 冻结范围 ZIP + manifest + 逐文件 hash；SQLite backup API 一致性备份与停服独占恢复 |
| §9 WPS | 适配器/映射/三方差异/冲突/调度/runner 已实现；真实授权不可得 → A01/A09 blocked（docs/wps-probe.md） |
| §10 CLI/安全 | assetctl 全子命令、预演/确认/等待/幂等/退出码；Bearer+cookie/CSRF、Keyring、审计、路径与格式校验 |
| §11 任务节奏 | 按 TASKS.json 依赖推进；每任务真实测试 + 证据 + 状态更新 |
| §12 验收 | 逐项结论见 docs/acceptance.md；技术门槛（schema/文件/API/性能/安全/视觉）均有证据 |

## 与方案的已知偏差（详见 docs/decisions.md）

- 依赖锁定经镜像完成（版本/hash 与官方一致），Node 版本高于建议。
- `/products` 暂无服务端排序参数（前端本地排序，写操作使用稳定 ID）。
- `/image-sets` 的 tag_ids 为逗号串，`/assets` 为重复 query 参数（前端已适配；后续可统一）。
- 恢复为 CLI 管理员操作（停服+独占锁），不暴露普通 HTTP 写接口。
