"""下载/更新工坊离线快照（社区公开抢救镜像 + 增量 fork）。

上游工坊服务器 cfokwwchar.ok-script.com 与 okwwcharcode.ok-script.com 已下线。
本仓库随附 teams.json、teams/*.json 索引和 codes/*.zip 代码包：
只带索引不带 zip 会导致「工坊能看见队伍、点导入却报 WinError 10054」。

数据源：
- MIRROR: yamadafz/ok-ww-char-code —— 原 ok-oldking/ok-ww-char-code 的完整快照（基线）
- EXTRA:  gangtaiyouxi-alt/ok-ww-char-code —— XJTU-WW 目录的超集，多 12 个配置

脚本以 EXTRA 的索引为准（队伍/配置更全），把每个配置的下载链接重写到
raw.githubusercontent.com（CharacterCodeTab 的 WORKSHOP_ARCHIVE_HOSTS 白名单），
镜像已有的包指向 MIRROR、增量包指向 EXTRA，两者都能联网取；取不到时工坊会
回退到随包附带的 codes/*.zip。同名包（镜像与 fork 内容不同）一律保留镜像版，
不覆盖本地已有 zip。WORKSHOP-NOTICES.md 取自 EXTRA（署名最全）。

    python tools/download_workshop_cache.py

会把 teams.json、teams/、codes/、WORKSHOP-NOTICES.md 写入仓库根目录的 workshop_cache/。
安装脚本会自动把该目录复制到 ok-ww 的 configs/workshop_cache。
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import urllib.parse
from pathlib import Path

MIRROR = 'https://github.com/yamadafz/ok-ww-char-code.git'
EXTRA = 'https://github.com/gangtaiyouxi-alt/ok-ww-char-code.git'
MIRROR_RAW = 'https://raw.githubusercontent.com/yamadafz/ok-ww-char-code/main/'
EXTRA_RAW = 'https://raw.githubusercontent.com/gangtaiyouxi-alt/ok-ww-char-code/main/'
SOURCE = Path(__file__).resolve().parent.parent
TARGET = SOURCE / 'workshop_cache'


def clone(url: str, dest: Path) -> None:
    print(f'cloning {url} ...')
    subprocess.run(['git', 'clone', '--depth', '1', url, str(dest)], check=True)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix='okww-workshop-') as tmp:
        tmp_path = Path(tmp)
        mirror = tmp_path / 'mirror'
        extra = tmp_path / 'extra'
        clone(MIRROR, mirror)
        clone(EXTRA, extra)

        mirror_index = json.loads((mirror / 'teams.json').read_text(encoding='utf-8'))
        index = json.loads((extra / 'teams.json').read_text(encoding='utf-8'))
        mirror_names = {c['filename'] for t in mirror_index['teams'] for c in t['codes']}

        # 索引元数据: 说明这是定制版的离线快照, 而不是失效的上游站点
        index['repository'] = 'ok-ww-cloud (offline snapshot)'
        index['pageUrl'] = 'https://github.com/Jn6661314/ok-ww-cloud/tree/main/workshop_cache'
        index['jsonUrl'] = MIRROR_RAW + 'teams.json'

        TARGET.mkdir(parents=True, exist_ok=True)
        for team in index['teams']:
            team['jsonUrl'] = MIRROR_RAW + 'teams/' + team['slug'] + '.json'
            for code in team['codes']:
                name = code['filename']
                base = MIRROR_RAW if name in mirror_names else EXTRA_RAW
                url = base + 'codes/' + urllib.parse.quote(name)
                code['downloadUrl'] = url
                code['rawUrl'] = url

        (TARGET / 'teams.json').write_text(
            json.dumps(index, ensure_ascii=False, indent=2), encoding='utf-8')
        teams_dir = TARGET / 'teams'
        teams_dir.mkdir(parents=True, exist_ok=True)
        for team in index['teams']:
            (teams_dir / f"{team['slug']}.json").write_text(
                json.dumps(team, ensure_ascii=False, indent=2), encoding='utf-8')

        codes_dir = TARGET / 'codes'
        codes_dir.mkdir(parents=True, exist_ok=True)
        added = 0
        for team in index['teams']:
            for code in team['codes']:
                name = code['filename']
                dst = codes_dir / name
                if dst.is_file():
                    continue  # 同名包保留镜像版, 不覆盖
                src = (extra / 'codes' / name) if (extra / 'codes' / name).is_file() else (mirror / 'codes' / name)
                if src.is_file():
                    shutil.copy2(src, dst)
                    added += 1
                else:
                    print(f'WARNING: zip not found in either source: {name}')

        notices = extra / 'WORKSHOP-NOTICES.md'
        if notices.is_file():
            shutil.copy2(notices, TARGET / 'WORKSHOP-NOTICES.md')

        print(f"index: {index['totalTeams']} teams / {index['totalCodes']} codes, added {added} zips")
    print(f'done: {TARGET}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
