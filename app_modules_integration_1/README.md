# app_modules_integration_1

本包处理 `app_framework_1` 的 APP 生成产物。入口为 `app_binding_assistant.py` 和 `app_binding_code_generator.py`。本包包含 17 个功能 Python 模块及包初始化文件，全部项目内导入使用本包的相对导入。

```bash
python -m app_modules_integration_1.app_binding_assistant --help
python -m app_modules_integration_1.app_binding_code_generator --help
```

也可直接运行入口文件。包目录与 GLUE 解压到同级 `app_modules_integration_1/` 的部署目录均支持独立运行及修复子进程导入。

本包的静态资源已经独立保存：

- `skills/build-compile-repair/SKILL.md`：编译修复 skill，复制自原部署 ZIP，保留原修复权限。
- `resources/business_requirements.md`：默认业务需求参考文档，复制自原 GLUE 部署资源。应用特定的需求仍可通过 `--requirements` 显式提供。

资源路径基于模块的 `__file__`，不依赖当前工作目录。编译修复默认从包内 skill 创建本地快照，不下载远程 skill，也不读取共享 `BUILD_REPAIR_SKILL_DIR/URL` 环境变量。`--repair-skill-url` 已禁用；显式 `--repair-skill-dir` 必须位于包目录内。绑定分析入口未指定需求文档时读取包内默认文档。

`integration_contracts.py` 和 `html_binding_hints.py` 保存绑定契约、HTML 提示词读取及接线辅助逻辑。契约修复的提示词已内嵌在 Python 模块中，临时 JSON、skill 和缓存均由本次任务生成，不依赖包外预部署资源。集成针对已有应用工程，不需要应用骨架 template 目录。

从项目根目录执行：

```bash
python compress_zip.py app_modules_integration_1
```

生成 `app_modules_integration_1.zip`，ZIP 顶层为 Python 模块及 module_manifest.json，保留内部 `skills/`、`resources/` 目录，不包含外层 app_modules_integration_1/，也不需要内嵌 skill ZIP。将 ZIP 上传到 GLUE 使用的 `build_tool/tool/ai_solution/app_modules_integration_1.zip`。

dev/prod 集成 GLUE 一次下载该 ZIP，校验模块、资源清单及 SHA-256，暂存校验通过后安装到 GLUE 脚本旁的 `app_modules_integration_1/`，并从该目录加载包。不会逐个下载 Python 模块或另行下载默认业务文档。`module_manifest.json` 的 package、模块清单和资源哈希与部署包一致；修改模块或静态资源后应同步更新相应哈希再打包。

Python 第三方依赖及 Android/Flutter/OpenHands 工具链由运行环境提供。APP、API SDK、RC 产物和应用特定的业务文档属于任务输入，继续使用原有参数；模型调用和产物上传仍使用配置的服务。本次资源改动不修改其他框架包。

默认集成本地输出为 `outputs/integration_1/<appid>/`。 集成 1 保留原有的 GitLab 归档路径。

## 集成接线与审核

`app_framework_1` 交付 UI、路由和页面清单。API SDK 由 `api_sdk` 交付。集成脚本消费这些产物和包含采集 AAR 及其契约的 RC 包，通过现有接线契约连接 SDK 调用、输入来源与结果处理。

集成从已校验的副本读取页面绑定提示及接线契约。缺失规则、冲突规则、未确认的接口映射和未接通的业务分支进入审核清单，其余有效调用链继续处理。

集成输出 `integration_wiring_statistics.json`。报告汇总 `total`、`wired` 和 `review`，并列出 API 接线、采集接线及待确认事项的统计和明细。编译、输入完整性和上传结果各有对应诊断。
