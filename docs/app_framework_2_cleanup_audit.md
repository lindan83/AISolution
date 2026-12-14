# app_framework_2 资源抽取与清理审计

本次检查生成入口、包内所有条件/函数中的导入、仓库调用和回归测试，以及按路径读取和整目录复制的模板/资源。仅删除无代码/测试/反射名称引用的旧函数；共享解析器保持与集成包一致。

## XML 文案处理

原抽取器仅接受 res/ 路径，遗漏 app/src/main/res/ 和 src/main/res/；原扫描结果只警告，且编译修复后未再次扫描。现覆盖全部资源路径、单双引号、数字、符号及多语言文本，复用已有资源，保留 tools 预览文案、主题/资源引用和数据绑定表达式。生成后及编译修复后均执行确定性 XML 抽取，确认残留 XML 文案会阻止交付；修复后资源变化会重新编译。

当前 Xtingo 产物：17 个布局文件更新，新增 54 条字符串资源，硬编码检查为 0；assembleDebug 成功。

## 清理结果

- 删除 47 个无引用函数，共 941 行。
- 删除包内 44 个字节码/系统缓存文件，并添加包内忽略规则。
- 生成入口递归引用 44 个包内 Python 模块；local_option_catalogs.py 虽不在入口链路内，仍由仓库回归测试直接引用，保留。
- resources/ 内置基线、国家配置、KYC/业务接线模板和滚轮资源均有调用或动态路径引用，保留。
- template/ 部分资源通过目录整体复制、Android 资源变体解析或 Flutter 工具调用使用，保留。
- Kotlin 解析器与集成包的文件一致性契约保留；未改动集成包。

### 删除函数明细

| 文件 | 函数 | 删除行数 |
|---|---|---:|
| app_framework_2/android_utils.py | apply_fix_include_xml | 19 |
| app_framework_2/android_utils.py | apply_fix_view_binding_include_usage | 14 |
| app_framework_2/android_utils.py | build_layout_map | 9 |
| app_framework_2/android_utils.py | create_android_main_activity | 35 |
| app_framework_2/android_utils.py | extract_all_view_ids | 3 |
| app_framework_2/android_utils.py | find_related_layout | 33 |
| app_framework_2/android_utils.py | fix_view_binding_include_usage | 6 |
| app_framework_2/app_builder2.py | code_generation_image_index | 21 |
| app_framework_2/app_builder2.py | code_generation_image_paths | 15 |
| app_framework_2/app_builder2.py | compile_project | 19 |
| app_framework_2/app_builder2.py | compress_image | 22 |
| app_framework_2/app_builder2.py | design_image_files | 8 |
| app_framework_2/app_builder2.py | fix_code_by_errors | 39 |
| app_framework_2/app_builder2.py | html_directory | 2 |
| app_framework_2/app_builder2.py | load_pillow_image | 36 |
| app_framework_2/app_builder2.py | parse_errors | 23 |
| app_framework_2/app_builder2.py | read_image_size | 10 |
| app_framework_2/app_builder2.py | should_auto_fix_file | 8 |
| app_framework_2/build_repair_utils.py | _extract_build_compile_repair_skill | 33 |
| app_framework_2/builder2_utils.py | _canonical_backing_property_refactor | 70 |
| app_framework_2/builder2_utils.py | _canonical_repair_dart | 26 |
| app_framework_2/builder2_utils.py | _canonical_repair_kotlin | 29 |
| app_framework_2/builder2_utils.py | _pair_additive_jvm_imports | 30 |
| app_framework_2/builder2_utils.py | builder2_model_state_projections | 64 |
| app_framework_2/builder2_utils.py | builder2_runtime_expression_text | 17 |
| app_framework_2/builder2_utils.py | source_fingerprint | 13 |
| app_framework_2/common_utils.py | format_date | 2 |
| app_framework_2/common_utils.py | load_files_from_disk | 10 |
| app_framework_2/common_utils.py | with_append_name | 6 |
| app_framework_2/common_utils.py | write_app_page_statistics | 8 |
| app_framework_2/common_utils.py | zip_dir | 12 |
| app_framework_2/compose_utils.py | apply_compose_drawable_fix_to_files | 14 |
| app_framework_2/compose_utils.py | apply_compose_password_text_fields | 9 |
| app_framework_2/compose_utils.py | create_compose_extra_components | 6 |
| app_framework_2/compose_utils.py | deduplicate_compose_components | 58 |
| app_framework_2/compose_utils.py | extract_compose_composables | 29 |
| app_framework_2/compose_utils.py | find_duplicate_compose_components | 23 |
| app_framework_2/compose_utils.py | fix_compose_password_text_fields | 16 |
| app_framework_2/compose_utils.py | generate_compose_component_file | 16 |
| app_framework_2/compose_utils.py | hash_code | 3 |
| app_framework_2/compose_utils.py | make_composable_public | 10 |
| app_framework_2/compose_utils.py | normalize_code | 17 |
| app_framework_2/compose_utils.py | remove_compose_components | 3 |
| app_framework_2/compose_utils.py | remove_compose_drawable_usage | 31 |
| app_framework_2/compose_utils.py | write_code | 6 |
| app_framework_2/flutter_utils.py | canonicalize_flutter_dependency_version_repair | 38 |
| app_framework_2/interaction_inputs.py | render_compose_dependent_option_selection | 20 |

## 验证

292 项相关回归通过，覆盖三平台导航、UI/接线契约、共享解析器、资源抽取、缓存路径及集成兼容性；当前 Android 工程重新构建 Debug APK 成功。
