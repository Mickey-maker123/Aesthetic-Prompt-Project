"""Developer-only refresh of explicitly reviewed generic distribution files."""
import argparse
from pathlib import Path
from store import VERSION, digest, inside, require, write_json, read_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reviewed', action='store_true', required=True,
                        help='Assert that each included generic file was checked for private material')
    parser.add_argument('--add', action='append', default=[], help='Explicit newly reviewed project-relative generic file')
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    manifest_path = root / 'distribution-manifest.json'
    existing = read_json(manifest_path)
    files = sorted(set(existing['files']) | set(args.add))
    allowed_roots = {'scripts', 'tests', 'docs', 'templates', 'evaluations', '.agents'}
    allowed_files = {'LICENSE', 'AGENTS.md', 'README.md', '.gitignore', '.gitattributes'}
    hashes = {}
    for rel in files:
        path = inside(root, rel)
        normalized = path.relative_to(root)
        require(normalized.as_posix() in allowed_files or normalized.parts[0] in allowed_roots, '运行数据不能进入通用分发清单')
        require(path.is_file() and '__pycache__' not in normalized.parts, '文件不存在或属于缓存')
        hashes[normalized.as_posix()] = digest(path.read_bytes())
    write_json(manifest_path, {'version': VERSION, 'files': hashes})
    print(f'Refreshed {len(hashes)} reviewed generic files. Run tests and export-clean next.')


if __name__ == '__main__':
    main()
