# 固定接口 path 明文值策略

脚本：`check_api_plaintext_paths.py`。输入只使用现有策略执行器传来的 `smalis`：

```python
init(smalis, whitelist_smalis=None)  # 返回 (0, "success")
strategy_api_plaintext_paths(smalis, whitelist_smalis=None)
```

没有 CLI、API 文档、appid 或 report 参数。仅依赖 Python 标准库。

## 检查规则

维护脚本中的 `API_PLAINTEXT_PATHS` 固定名单，目前选取 10 个代表性接口值。
逐个检查 Smali 方法的 `content`；对象提供完整 `content` 时也检查完整内容。
仅有文件路径的 Smali 对象可回退到读取该 Smali 文件。

每个名单项自动产生四种子串匹配形式。例如 `/security/initDeviceSeed` 检查：

```text
/security/initDeviceSeed
security/initDeviceSeed
/initDeviceSeed
initDeviceSeed
```

区分大小写，不使用业务路径启发式。前缀路径和带后缀的名称也会命中，
如 `/tifi-slice/security/initDeviceSeed`、`initDeviceSeedV2`。
保留完整 Smali 文本检查，因此文本中的同名函数、变量或注释也可能触发。
没有出现在 Smali 内容中的对象属性名称不会单独检查。
每个名单项在同一内容中只记录一次，优先记录最完整的匹配形式。
多个名单项具有相同接口名称时，裸名称会同时匹配这些名单项。
名单之外、且不包含上述匹配形式的其他内容不会触发本策略。

`whitelist_smalis` 仅用于兼容执行器函数签名，不豁免固定名单中的明文值。

Flutter 的 Dart path 不在 Smali 中，因此补充检查当前包的 `libapp.so`。
按参考脚本 `_found_sensitive_business_keywords` 的目录查找方式，
直接使用 `context_strategy_executor.SAVE_PATH`：先递归查找名为 `lib` 的目录，
再递归查找每个 `lib` 中名为 `libapp.so` 的文件，重复发现的文件只扫描一次。
不再从 `smalis.file` 推断目录，也不限制反编译目录层级或 ABI 目录层级。
没有 SAVE_PATH 或没有 lib 时，与参考函数一样跳过 Flutter 扫描。
日志打印传入的 SAVE_PATH 和发现的 lib 目录。
只采用参考函数的路径查找方式；明文判断保持任意 ABI 命中即失败，
不使用参考业务关键词策略中的跨 ABI 交集，避免遗漏单一 ABI 的泄露。
支持 UTF-8、UTF-16LE/BE；任意 ABI 命中即失败，不需要额外参数。

## 返回值

- 未命中：`(0, "未发现指定接口 path 明文")`。
- 命中：`(-1, "发现接口 path 明文：" + JSON证据列表)`。
- 读取异常：`(-1, "API path 明文检查失败：...")`。

证据中的 `path` 保留完整名单值，`matched` 记录实际命中的形式，另含 Smali 文件、类、方法和内容内行号，或 so 文件及字节偏移。
这是固定名单检查，不声明其他未列出的路径不存在。

## 验证

```bash
.venv/bin/python -B -m unittest test_check_api_plaintext_paths -q
.venv/bin/python -B reports/api-plaintext-policy/validate.py
```

验证脚本只通过 `smalis` 和执行器已有的 `SAVE_PATH` 调用策略，不给策略传入额外参数。
结果见 `../reports`。

## 跨包路径排查

当前严格按参考函数搜索 SAVE_PATH 的子目录，不合并 Smali 所在目录或其他来源。
执行器应传入当前任务目录；其下可以包含多层解包/反编译目录。
当前任务目录之外的兄弟任务不会被搜索。
如果 SAVE_PATH 本身指向其他任务或 gluesource 共享目录，仍会搜索那个目录中的包；
参考函数本身无法从共享目录确定当前应用。需根据打印的 SAVE_PATH 修正执行器上下文。
