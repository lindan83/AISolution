
# Support direct execution while keeping every project import package-local.
if __package__ in (None, ''):
    import sys as _package_sys
    from pathlib import Path as _PackagePath
    _package_sys.path.insert(0, str(_PackagePath(__file__).resolve().parent.parent))
    __package__ = 'app_modules_integration_2'
    if _PackagePath(__file__).resolve().parent.name != __package__:
        import types as _package_types
        _package = _package_types.ModuleType(__package__)
        _package.__path__ = [str(_PackagePath(__file__).resolve().parent)]
        _package_sys.modules.setdefault(__package__, _package)
    _package_sys.modules.setdefault(__package__ + '.' + _PackagePath(__file__).stem,
                                    _package_sys.modules[__name__])

import base64
from pathlib import Path
from typing import Optional, Tuple, Union
from urllib.parse import quote

import requests

GITLAB_URL = 'https://gitlab.xcreditech.com'
PROJECT_IDS = {
    "gen_apps": "1449",
    "gen_network_sdk": "1468",
    "gen_context_isolation_tar": "1571",
    "gen_integration_app": "1609",
    "gen_risk_control_applist_tar": "1613",
    "gen_risk_control_device_tar": "1622",
    "gen_risk_control_tar": "1684",
}
PRIVATE_TOKEN = 'Z2xwYXQtX2pKc1BiX0t3aDFoNEFwMnVFVG8='


def get_gitlab_headers(content_type: Optional[str] = None) -> dict:
    """构造 GitLab API 请求头。"""
    headers = {
        'PRIVATE-TOKEN': base64.b64decode(PRIVATE_TOKEN).decode()
    }
    if content_type:
        headers['Content-Type'] = content_type
    return headers


def is_gitlab_url(url: str) -> bool:
    """判断是否为当前 GitLab 地址。"""
    return str(url or '').strip().lower().startswith(GITLAB_URL.lower() + '/')


def download_file_from_gitlab(url: str, target_file: Union[str, Path], timeout: int = 120) -> None:
    """使用 PRIVATE_TOKEN 从 GitLab 下载文件到本地。"""
    target_path = Path(target_file)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    response = requests.get(url, headers=get_gitlab_headers(), stream=True, timeout=timeout)
    response.raise_for_status()
    with target_path.open('wb') as output:
        for chunk in response.iter_content(chunk_size=8192):
            if chunk:
                output.write(chunk)


def upload_file_to_gitlab(
        project_id: str,
        file: Union[bytes, str, Path],
        repo_file_path: str,
        branch: str = "master",
        commit_message: Optional[str] = None,
        overwrite: bool = True
) -> Tuple[bool, Optional[str], Optional[str]]:
    """
        上传文件到 GitLab 仓库。
        :param project_id gitlab项目ID
        :param file: 文件二进制数据或路径
        :param repo_file_path: GitLab 仓库内文件路径，例如：
                               "docs/sdk.zip"
                               "output/api/sdk-doc.md"
                               "artifacts/generated/sdk.zip"
        :param branch 远程分支名称
        :param commit_message: 提交信息；为空时自动生成
        :param overwrite 如果文件已存在是否覆盖
        :return: (success, error_message, download_url)
        """
    if isinstance(file, bytes):
        file_bytes = file
    else:
        if isinstance(file, str):
            file_path: Path = Path(str(file))
        elif isinstance(file, Path):
            file_path: Path = file
        else:
            return False, "file is invalid", None

        if not file_path.exists() or not file_path.is_file():
            return False, "file_path is invalid", None

        file_bytes = file_path.read_bytes()

    if not file_bytes:
        return False, "file_bytes is empty", None

    repo_file_path = repo_file_path.strip("/")
    if not repo_file_path:
        return False, "repo_file_path is empty", None

    url = f"{GITLAB_URL}/api/v4/projects/{project_id}/repository/commits"
    headers = get_gitlab_headers('application/json')
    action = "update" if overwrite else "create"
    content = base64.b64encode(file_bytes).decode("utf-8")

    data = {
        "branch": branch,
        "actions": [
            {
                "action": action,
                "file_path": repo_file_path,
                "content": content,
                "encoding": "base64"
            }
        ],
        "commit_message": commit_message or f"{action} {repo_file_path}",
    }

    def build_download_url() -> Optional[str]:
        """获取文件下载链接(raw)"""
        project_resp = requests.get(
            f"{GITLAB_URL}/api/v4/projects/{project_id}",
            headers=headers,
        )
        if not project_resp.ok:
            return None

        path = project_resp.json()["path_with_namespace"]

        return (
            f"{GITLAB_URL}/{path}/-/raw/"
            f"{quote(branch, safe='')}/"
            f"{quote(repo_file_path, safe='/')}"
        )

    response = requests.post(url, headers=headers, json=data)
    if response.ok:
        return True, None, build_download_url()

    # 如果 overwrite=True，但 update 失败，可能是文件不存在，则尝试 create
    response_text = response.text.lower()
    if overwrite and (
            "does not exist" in response_text or
            "a file with this name doesn't exist" in response_text or
            "file does not exist" in response_text):
        data["actions"][0]["action"] = "create"
        data["commit_message"] = commit_message or f"add {repo_file_path}"

        response = requests.post(url, headers=headers, json=data)
        if response.ok:
            return True, None, build_download_url()

    return False, response.text, None
