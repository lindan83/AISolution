import json
import urllib.request
from pathlib import Path

URL = (
    "https://raw.githubusercontent.com/openai/codex/main/"
    "codex-rs/models-manager/models.json"
)

OUTPUT = Path.home() / ".codex" / "litellm-models.json"

# 自定义模型 ID: (官方模板 ID, 选择器显示名称)
MODEL_MAP = {
    "mib-gpt-6.2-sol": (
        "gpt-6.2-sol",
        "MIB GPT-6.2 Sol",
    ),
    "mib-gpt-6.1-sol": (
        "gpt-6.1-sol",
        "MIB GPT-6.1 Sol",
    ),
    "mib-gpt-6-sol": (
        "gpt-6-sol",
        "MIB GPT-6 Sol",
    ),
    "mib-gpt-5.6-sol": (
        "gpt-5.6-sol",
        "MIB GPT-5.6 Sol",
    ),
    "mib-gpt-5.6-terra": (
        "gpt-5.6-terra",
        "MIB GPT-5.6 Terra",
    ),
    "deepseek-v4-flash": (
        "gpt-6-sol",
        "DeepSeek V4 Flash",
    ),
}

request = urllib.request.Request(
    URL,
    headers={"User-Agent": "Codex-LiteLLM-Catalog-Generator"},
)

with urllib.request.urlopen(request, timeout=30) as response:
    official_catalog = json.load(response)

templates = {
    model["slug"]: model
    for model in official_catalog["models"]
}

generated = []

for priority, (custom_id, info) in enumerate(MODEL_MAP.items(), start=1):
    template_id, display_name = info

    if template_id not in templates:
        raise RuntimeError(
            f"官方目录中找不到模板模型: {template_id}"
        )

    # 复制完整模型元数据，避免遗漏当前版本要求的字段
    model = json.loads(json.dumps(templates[template_id]))

    # slug 必须与 LiteLLM 接受的模型 ID 完全一致
    model["slug"] = custom_id
    model["display_name"] = display_name
    model["description"] = f"通过 LiteLLM 调用：{custom_id}"
    model["priority"] = priority

    # 避免显示官方模型的升级提示
    model["upgrade"] = None
    model["availability_nux"] = None

    generated.append(model)

OUTPUT.parent.mkdir(parents=True, exist_ok=True)
OUTPUT.write_text(
    json.dumps({"models": generated}, ensure_ascii=False, indent=2)
    + "\n",
    encoding="utf-8",
)

# 验证生成文件可以解析，且 slug 唯一
check = json.loads(OUTPUT.read_text(encoding="utf-8"))
slugs = [m["slug"] for m in check["models"]]

assert len(slugs) == len(set(slugs))
assert slugs == list(MODEL_MAP.keys())

print(f"生成成功: {OUTPUT}")
print(f"模型数量: {len(slugs)}")
for model in check["models"]:
    print(f'  {model["slug"]} -> {model["display_name"]}')