# OpenHands 编译修复与 XXL-JOB 部署

## 角色与执行边界

`app_binding_code_generator.py` 保留 L1/L2 规则修复；显式启用 OpenHands 后，剩余错误交给 L3。OpenHands 只编辑隔离的候选项目，独立编译/分析、目标重建和 Android 打包仍由脚本负责。构建失败不阻止 GitLab 归档上传。

OpenHands 使用单独的可终止 Python 子进程；`--repair-agent-python` 可指定安装 SDK 的 Python，避免任务解释器与 SDK 环境不一致。不配置时使用任务当前解释器。主进程 `--help`、规则修复不会导入 SDK，也不会自动 pip 安装或升级。

## 执行机依赖

在部署阶段而不是任务执行中准备虚拟环境。此改动实测 SDK/tools 版本为：

```bash
python3.12 -m venv /opt/build-repair/venv
/opt/build-repair/venv/bin/python -m pip install \
  'openhands-sdk==1.55.1' 'openhands-tools==1.55.1'
```

这些是部署路径示例，并非脚本写死路径。任务本身所需 Python 依赖和编译工具仍需按项目环境准备；OpenHands worker 会导入同一集成脚本，因此该虚拟环境也需具有其依赖。

由执行机密钥配置注入 `LLM_API_KEY`、`LLM_MODEL`、`LLM_PROVIDER`、`LLM_BASE_URL`，不要把 API key 放进 XXL-JOB 参数、技能 ZIP、提示词或归档。Android 验证需要正确的 `JAVA_HOME`、`ANDROID_HOME`；Flutter 还需要 `FLUTTER_HOME`。

## 本地打包的修复资源

修复 skill 随各自的模块 ZIP 部署，不依赖项目根目录或开发者 home 下的技能目录：

- app_framework_1、app_framework_2 默认读取包内 `skills/ui-build-repair/SKILL.md`。
- app_modules_integration_1 和 app_modules_integration_2 各自读取包内 `skills/build-compile-repair/SKILL.md`，业务需求参考文档位于 `resources/business_requirements.md`。

集成 GLUE 分别下载对应的集成包 ZIP，并将模块和资源安装到各自目录。显式指定的 repair-skill-dir 必须位于对应包目录内。

仅在进入 L3 时，将包内 skill 复制到该修复尝试的临时目录，校验并记录其来源、路径、版本和 SHA-256。缺失或非法的 skill 会明确失败，不能回退到已删除的根目录副本或远程资源。

## 完整任务命令（包内 skill）

在项目根目录：

```bash
python -m app_modules_integration_1.app_binding_code_generator \
  --appid anchorfin-kenya \
  --app-input outputs \
  --api-input outputs/api \
  --integration-output outputs/integration_1 \
  --app-version 1.0.0 \
  --app-generation-version 1 \
  --api-generation-version 1 \
  --version 1 \
  --gitlab-project-id 1609 \
  --gitlab-branch master \
  --validation-level manifest \
  --verify-build --auto-fix-build --max-fix-rounds 2 \
  --repair-agent-backend openhands \
  --repair-agent-python /opt/build-repair/venv/bin/python \
  --repair-agent-max-iterations 20 \
  --max-agent-rounds 2 \
  --repair-agent-timeout-seconds 300 \
  --build-timeout-seconds 600 \
  --repair-time-budget-seconds 1200 \
  --overwrite
```

默认命令不需要 skill 路径、URL 或 SHA256 参数，使用随集成包部署的本地 skill。OpenHands 模式不需要 `--repair-agent-command`；该参数保留给兼容的外部 CLI 后端。

## 部署验收

- 发布集成脚本、公共依赖（包括 `openhands_utils.py`）、skill 包作为版本匹配的一组；不能只下发单个 Python 文件。
- 在实际执行机验证 worker 指定 Python 的 SDK/tools 导入、LLM 网络访问、skill 内容与版本、编译工具路径。
- 用小型已知编译错误执行一次 L3；检查候选 diff、目标编译和 APK 包装的真实退出码。离线 SDK seam 测试不等于真实模型修复成功。
- workspace 是工作目录，不是 OS 沙箱。推荐专用账号/受限容器；禁止 agent 安装依赖、上传、提交、改签名与构建配置。
- 当前守卫保守；合法重命名可能被拒绝。日志与报告必须保留失败原因，不能以删除业务代码换编译通过。
