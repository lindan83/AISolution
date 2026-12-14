# 独立的 Python 模块目录

| 目录 | 对外入口 | 业务 Python 文件数 |
|---|---|---:|
| app_framework_1 | app_builder.py | 19 |
| app_framework_2 | app_builder2.py | 21 |
| api_sdk | api_sdk_generator.py | 13 |
| app_modules_integration_1 | app_binding_assistant.py、app_binding_code_generator.py | 17 |
| app_modules_integration_2 | app_binding_assistant.py、app_binding_code_generator.py | 17 |

集成 1 处理 app_framework_1 的产物，集成 2 处理 app_framework_2 的产物。两个集成包各自包含接线契约、绑定提示读取和修复资源。

每个目录另有 `__init__.py`。依赖分析覆盖全部函数和条件分支的项目内递归导入。尚未收窄混合工具的目录可能仍包含其他入口名称的内部副本；它们属于当前目录，不会调用另一个目录的源码。

项目内模块使用包内相对导入。同名模块在独立包中拥有不同的 Python 模块身份，可以在同一进程中共存。两个 app_framework 目录有独立的 template/。api_sdk 使用入口内嵌的 SDK 源码模板，两个集成包在已有工程上接线。

从项目根目录运行：

```bash
python -m app_framework_1.app_builder --help
python -m app_framework_2.app_builder2 --help
python -m api_sdk.api_sdk_generator --help
python -m app_modules_integration_1.app_binding_assistant --help
python -m app_modules_integration_1.app_binding_code_generator --help
python -m app_modules_integration_2.app_binding_assistant --help
python -m app_modules_integration_2.app_binding_code_generator --help
```

也可直接运行对应目录的入口文件。Python 调用示例：

```python
from app_framework_1 import app_builder
from app_framework_2 import app_builder2
from api_sdk import api_sdk_generator
from app_modules_integration_1 import app_binding_assistant, app_binding_code_generator
```

后续直接修改对应目录中的入口和依赖，不再从根目录同步。已迁移脚本的根目录同名副本已删除，调用应使用上述包路径。根目录保留 GLUE、压缩、依赖分析等未迁移工具。

集成 dev/prod GLUE 分别下载 `app_modules_integration_1.zip` 和 `app_modules_integration_2.zip`。校验 ZIP 中的包名和哈希后，安装到 GLUE 脚本旁的对应包目录。两条流程的本地输出基目录分别为 `outputs/integration_1` 和 `outputs/integration_2`。集成 1 沿用原 GitLab 归档路径，集成 2 使用 `integration_2/` 前缀。

运行 `python compress_zip.py app_framework_1` 或 `python compress_zip.py app_framework_2` 可生成对应框架 ZIP；默认输出到源目录旁，归档中去掉源目录这一层，保留内部资源目录。可用 `-o` 指定输出路径。压缩结果需要手动上传到远程下载目录。

两个 app_framework 目录均直接使用 template/。修改集成包后，同步其 module_manifest.json 中的模块哈希，再运行 `python compress_zip.py app_modules_integration_1` 或 `python compress_zip.py app_modules_integration_2`。

设计稿、输出目录、模型配置和业务参数保留原语义。默认相对输出路径仍相对于运行工作目录；需要输出目录隔离时从对应目录运行或指定独立输出位置。

依赖分析脚本默认分析上述七个入口，支持通过参数显式分析其他文件。
