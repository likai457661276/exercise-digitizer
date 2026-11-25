# 数据与运维

## 数据模型

| 数据 | 存储与一致性 |
|---|---|
| 资源 | `resources` 保留原文件名、类型、哈希和相对存储键，同字节文件复用 |
| 解析执行 | `parse_runs` 记录来源、父执行、OCR 配置、外部批次 ID、截止时间、原始包及原始条目索引 |
| 实验快照 | `exercise_snapshots` 按执行和阶段唯一。自动内容和人工标准完成后均可独立读取 |
| 习题 | `exercises` 记录身份、状态和两个版本指针，`exercise_versions` 保存每次草稿及发布内容，标签和附件归属版本 |
| 事件与评估 | `review_events` 记录拆分、合并、排除、修订和时间，`evaluation_runs` 固定预测、标准和评估器版本 |

后端进程只在返回成功前提交业务事务。worker 在远程提交、归档、索引和发布候选等关键步骤保存状态。恢复时沿用原截止时间。无外部 ID 的中断提交需要显式重试，新的执行保留父执行关联。解析内容完全缺失时保留证据并标记失败。

## 备份与恢复

请在服务停止写入期间配套备份数据库和文件。以下命令以本地 Compose 默认数据库为例。

```sh
mkdir -p storage/backups
docker compose stop api worker
docker compose exec -T db pg_dump -U digitizer -Fc digitizer > storage/backups/digitizer.dump
tar -C storage -cf storage/backups/blobs.tar blobs
docker compose up -d --wait api worker
```

恢复演练先连接新数据库和新文件目录，避免影响当前数据。以下示例需要指定一个专用于恢复的、尚未创建的数据库名称。

```sh
docker compose exec -T db createdb -U digitizer digitizer_restore
docker compose exec -T db pg_restore -U digitizer -d digitizer_restore --no-owner --exit-on-error < storage/backups/digitizer.dump
mkdir -p storage/restored
tar -C storage/restored -xf storage/backups/blobs.tar
```

将开发进程的 `DATABASE_URL`、`STORAGE_DIR` 指向恢复目标。先运行 Alembic，再检查正式题列表、原文、配图和 ZIP，以文件哈希校验附件一致性。正式实例恢复时请使用与备份同一时间点的两份数据。
