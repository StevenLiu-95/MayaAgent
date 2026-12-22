---
name: example
description: Draft template — directories starting with _ are skipped by discovery.
---

# Skill 草稿说明

本目录名以 `_` 开头，**不会**被 MayaAgent 扫描。

要启用一个 Skill：

1. 在 Skills 根目录新建文件夹（名称用小写字母、数字与连字符）
2. 放入 `SKILL.md`，YAML frontmatter 至少包含 `name` 与 `description`
3. 在「扩展」页点击刷新

内置 Skill 与用户添加的 Skill 都放在插件根目录 `Skill/`。

参考规范：https://agentskills.io/specification
