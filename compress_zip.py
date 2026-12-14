"""压缩目录内容，ZIP 中不包含源目录这一层。"""

import argparse
import os
import tempfile
import zipfile
from pathlib import Path


# 模板直接随 template/ 打包，排除旧部署方式遗留的模板压缩包。
IGNORED_NAMES = {'.git', '__pycache__', '.pytest_cache', '.DS_Store', 'template.zip'}


def compress_directory(directory: Path, output: Path | None = None) -> Path:
    directory = Path(directory).resolve()
    if not directory.is_dir():
        raise NotADirectoryError(directory)
    output = Path(output).resolve() if output is not None else directory.with_suffix(directory.suffix + '.zip')
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=output.name + '.', suffix='.tmp', dir=output.parent)
    os.close(fd)
    temporary = Path(temporary)
    try:
        with zipfile.ZipFile(temporary, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(directory.rglob('*')):
                relative = path.relative_to(directory)
                if any(part in IGNORED_NAMES for part in relative.parts) or path.suffix in {'.pyc', '.pyo'}:
                    continue
                if path.resolve() in {output, temporary}:
                    continue
                if path.is_symlink():
                    raise ValueError(f'不支持符号链接: {path}')
                archive.write(path, arcname=relative.as_posix())
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path, help='需要压缩的目录')
    parser.add_argument('-o', '--output', type=Path, help='输出 ZIP 路径，默认位于源目录旁，文件名为目录名.zip')
    args = parser.parse_args()
    print(compress_directory(args.directory, args.output))


if __name__ == '__main__':
    main()
