import os

src_root = "/Users/lindan/data/projects/as_projects/NetworkDemo/app/src/main/java"
suffix = "Api"
ext_name = ".kt"

apis = []
for root, _, files in os.walk(src_root):
    for f in files:
        if f.endswith(f"{suffix}{ext_name}"):
            path = os.path.join(root, f)
            main_name = f.replace(f"{suffix}{ext_name}", "")
            apis.append(main_name)


lines = []
if ext_name == ".kt":
    for main_name in apis:
        lines.append(f"print({main_name}Api(sdk.apiClient).execute({main_name}Request()))")
elif ext_name == ".java":
    for main_name in apis:
        lines.append(f"System.out.println(new {main_name}Api(sdk.getApiClient()).execute(new {main_name}Request()))")
elif ext_name == ".dart":
    for main_name in apis:
        lines.append(f"print({main_name}Api(sdk.apiClient).execute({main_name}Request()))")

print("\n".join(lines))