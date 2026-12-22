"""一键导出 / 导入用户配置（账号登录态、多账号配置、键位校准等）。

为什么需要
----------
发布的绿色包**故意不含**任何登录态（Cookie、账号配置、键位校准）——这是隐私要求。
所以换新版本目录后，新包看到的是"全新安装"，必须把旧目录的用户数据迁过去。
本模块把这件事做成程序内的一键按钮。

识别范围（多位置 + 老布局兼容）
--------------------------------
用户数据在不同版本/安装方式下存放位置不同，导出时**同时扫描**两处并合并：

  working/                         (当前程序 cwd，新版布局)
    configs/**                     任务配置、多账号配置、键位校准、工坊缓存
    cache/playwright/**            Chrome/Edge profile —— Cookie 真正所在
    data/cloud_profiles/**         各账号独立 profile
    cloud_profiles/**              旧位置

  <app 根>/  (= working.parent，老安装布局)
    configs/** / cache/playwright/**
    cache_playwright/**            老名字（下划线，非 cache/playwright）
    cloud_profiles/**
    MultiAccountConfig.json / MultiAccountDailyTask.json / cloud_browser.json
                                   老布局直接放根目录的 JSON

zip 内部统一用 **相对 working 的规范路径** 存放（configs/、cache/playwright/、
data/cloud_profiles/）。导入时按规范路径还原，并兼容早期版本的 zip：
  - manifest v1/v2 都能读；
  - 老包里的 cache_playwright/、cloud_profiles/、根目录 JSON 会映射到规范位置。

被浏览器锁定的文件（Cookies/Sessions/BrowserMetrics 等，WinError 32/13）
逐文件跳过并记录到 skipped，不中断整个导出/导入。

本模块只读/写用户数据文件，**不读文件内容、不联网、不上传**，隐私安全。
"""

from __future__ import annotations

import datetime
import json
import os
import shutil
import tempfile
import zipfile
from contextlib import contextmanager
from pathlib import Path

# 规范路径（zip 内部 / 导入目标，均相对 working）
COPY_DIRS = (
    'configs',
    'cache/playwright',
    'data/cloud_profiles',
    'cloud_profiles',
)

# 老布局别名 -> 规范路径。扫描 working 和 app 根时按这些别名识别。
# 元组顺序：(实际目录相对根的路径, zip 内的规范前缀)
SCAN_SPECS = (
    ('configs', 'configs'),
    ('cache/playwright', 'cache/playwright'),
    ('cache_playwright', 'cache/playwright'),   # 老名字
    ('data/cloud_profiles', 'data/cloud_profiles'),
    ('cloud_profiles', 'cloud_profiles'),
)
# app 根目录下直接放的老 JSON -> 归到 configs/ 下
ROOT_JSON_TO_CONFIGS = (
    'MultiAccountConfig.json',
    'MultiAccountDailyTask.json',
    'cloud_browser.json',
)

MANIFEST_NAME = 'userdata-manifest.json'


@contextmanager
def _staged_write(target: Path, suffix: str):
    """同目录独占创建唯一临时文件, 刷盘关闭后再 ``os.replace`` 替换目标。

    临时文件名带随机后缀、以 ``O_EXCL`` 方式创建, 目录里已有的同名残留
    不会被截断、移走或删除; 异常时只清理本次自己创建的临时文件。
    """
    dst = tempfile.NamedTemporaryFile(dir=target.parent, suffix=suffix, delete=False)
    try:
        with dst:
            yield dst
        os.replace(dst.name, target)
    except BaseException:
        Path(dst.name).unlink(missing_ok=True)
        raise


def _scan_sources(working: Path) -> list[tuple[Path, str]]:
    """扫描 working 和其上级 app 根，返回 [(实际文件, zip 内规范相对路径), ...]。

    同一规范路径若两处都有，以 working 为准（较新），app 根的同名文件跳过。
    """
    working = Path(working).resolve()
    roots = [working]
    if working.parent != working:
        roots.append(working.parent)  # app 根（老布局）

    seen: set[str] = set()
    out: list[tuple[Path, str]] = []
    for root in roots:
        for actual, canon_prefix in SCAN_SPECS:
            base = root / actual
            if not base.is_dir():
                continue
            for path in sorted(base.rglob('*')):
                if not path.is_file():
                    continue
                arcname = f'{canon_prefix}/{path.relative_to(base).as_posix()}'
                if arcname in seen:
                    continue  # working 优先
                seen.add(arcname)
                out.append((path, arcname))
        # app 根直接放的 JSON -> configs/
        if root != working:
            for name in ROOT_JSON_TO_CONFIGS:
                src = root / name
                if src.is_file():
                    arcname = f'configs/{name}'
                    if arcname not in seen:
                        seen.add(arcname)
                        out.append((src, arcname))
    return out


def export_config(working: Path, archive_path: Path, *, progress=None) -> dict:
    """把 working + app 根的用户数据导出成 zip（多位置识别 + 老布局兼容）。

    返回 {'files', 'bytes', 'dirs', 'archive', 'skipped', 'sources'}。
    ``progress(message)`` 可选，用于 UI 显示进度。
    """
    working = Path(working)
    archive_path = Path(archive_path)
    if not working.is_dir():
        raise ValueError(f'working 目录不存在: {working}')
    archive_path.parent.mkdir(parents=True, exist_ok=True)

    sources = _scan_sources(working)
    # dirs 用规范路径（与老版一致），从 arcname 归入最长匹配的规范目录
    canon_dirs = ('cache/playwright', 'data/cloud_profiles', 'configs', 'cloud_profiles')
    dirs = []
    for _path, arcname in sources:
        matched = next((d for d in canon_dirs if arcname == d or arcname.startswith(d + '/')), None)
        if matched and matched not in dirs:
            dirs.append(matched)

    files = 0
    total = 0
    skipped = []
    with _staged_write(archive_path, '.zip.tmp') as dst:
        with zipfile.ZipFile(dst, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for path, arcname in sources:
                try:
                    with path.open('rb') as src, zf.open(arcname, 'w') as dst2:
                        shutil.copyfileobj(src, dst2)
                    files += 1
                    total += path.stat().st_size
                except OSError as exc:
                    # 浏览器锁定的文件（WinError 13/32）跳过，不中断整个导出
                    skipped.append(f'{arcname} ({exc.strerror or exc})')
            manifest = {
                # 保持 version=1：新增的 skipped/sources 字段是向下兼容的，老版导入忽略即可
                'version': 1,
                'created_at': datetime.datetime.now().isoformat(timespec='seconds'),
                'dirs': dirs,
                'files': files,
                'bytes': total,
                'skipped': skipped,
                'sources': ['working', 'app_root'],
            }
            zf.writestr(MANIFEST_NAME, json.dumps(manifest, ensure_ascii=False, indent=2))

    if progress:
        progress(f'已导出 {files} 个文件' + (f'，跳过 {len(skipped)} 个被占用文件' if skipped else ''))
    return {
        'files': files,
        'bytes': total,
        'dirs': dirs,
        'archive': str(archive_path),
        'skipped': skipped,
        'sources': ['working', 'app_root'],
    }


def inspect_archive(archive_path: Path) -> dict:
    """读取 zip 里的 manifest，用于导入前预览。不解压、不修改任何东西。

    兼容老备份：无 manifest 时按 zip 内文件推断 dirs（老包可能 manifest 缺失或极简）。
    """
    archive_path = Path(archive_path)
    if not archive_path.is_file():
        raise ValueError(f'导出文件不存在: {archive_path}')
    with zipfile.ZipFile(archive_path, 'r') as zf:
        names = zf.namelist()
        try:
            data = json.loads(zf.read(MANIFEST_NAME).decode('utf-8'))
        except (KeyError, ValueError):
            # 老备份兜底：从 zip 成员推断规范目录
            data = None
        if not isinstance(data, dict) or not data.get('dirs'):
            dirs = []
            for n in names:
                if n == MANIFEST_NAME or '/' not in n:
                    continue
                prefix = n.split('/', 1)[0]
                canon = _canon_prefix(prefix)
                if canon and canon not in dirs:
                    dirs.append(canon)
            if not dirs:
                raise ValueError('这不是有效的 ok-ww 配置导出包（缺少清单）')
            data = {'version': 0, 'dirs': dirs, 'files': len(names) - 1, 'bytes': 0,
                    'legacy': True}
    return data


def _canon_prefix(prefix: str) -> str | None:
    """把老布局的顶层目录名映射到规范前缀。"""
    mapping = {
        'configs': 'configs',
        'cache': 'cache/playwright',
        'cache_playwright': 'cache/playwright',
        'data': 'data/cloud_profiles',
        'cloud_profiles': 'cloud_profiles',
    }
    return mapping.get(prefix)


def _canon_member(name: str) -> str:
    """把 zip 成员名（可能老布局）映射到规范相对 working 路径。"""
    parts = Path(name).parts
    if not parts:
        return ''
    prefix = parts[0]
    if prefix == 'configs':
        return name
    if prefix == 'cache_playwright':
        return 'cache/playwright/' + '/'.join(parts[1:])
    if prefix == 'cache' and len(parts) >= 2 and parts[1] == 'playwright':
        return name
    if prefix == 'cloud_profiles':
        return name
    if prefix == 'data':
        return name
    # 根目录的老 JSON -> configs/
    if len(parts) == 1 and parts[0] in ROOT_JSON_TO_CONFIGS:
        return f'configs/{parts[0]}'
    return name  # 其余原样（安全校验在 import 里做）


def _is_login_path(canon: str) -> bool:
    """规范路径是否属于登录态（浏览器 profile / 账号 profile）。"""
    return canon.startswith(('cache/playwright/', 'data/cloud_profiles/', 'cloud_profiles/')) \
        or canon in ('cache/playwright', 'data/cloud_profiles', 'cloud_profiles')


def count_login_files(archive_path: Path) -> int:
    """统计包里登录态文件数量，供 UI 独立询问用户是否导入登录态。

    不依据包内 manifest 标记——直接数实际成员，防止伪造标记。
    """
    n = 0
    with zipfile.ZipFile(Path(archive_path), 'r') as zf:
        for member in zf.infolist():
            if member.is_dir() or member.filename == MANIFEST_NAME:
                continue
            raw = Path(member.filename)
            if raw.is_absolute() or '..' in raw.parts:
                continue
            if _is_login_path(_canon_member(member.filename)):
                n += 1
    return n


def _in_allowed_dir(canon: str) -> bool:
    """规范路径必须落在已知的用户数据目录内（防伪造成员写源码）。"""
    return any(canon == d or canon.startswith(d + '/') for d in COPY_DIRS)


def import_config(working: Path, archive_path: Path, *, include_login: bool = False,
                  progress=None) -> dict:
    """从 zip 覆盖式还原用户数据——严格三阶段，保证安全与可回退。

    兼容老备份（manifest v0/v1/v2、cache_playwright、根目录 JSON）。

    阶段 1（校验）：遍历所有成员做路径穿越 + 白名单校验，任何非法成员直接抛错，
      **一个文件都不写**（避免“后面校验失败、前面已改写”）。
    阶段 2（备份）：对每个待写目标先备份到 _userdata_backup_<时间戳>；备份失败的
      目标从写入计划剔除（**保持原文件不变**，绝不无备份覆盖）。
    阶段 3（写入）：只写已校验且已备份成功的目标。

    登录态（cache/playwright、data/cloud_profiles、cloud_profiles）默认不导入，
    必须由调用方显式 include_login=True（UI 应先独立询问用户并确认），
    **不能只依据包内 manifest 的标记**。

    返回 {'files', 'backup', 'dirs', 'skipped', 'login_files'}。
    """
    working = Path(working)
    archive_path = Path(archive_path)
    if not working.is_dir():
        raise ValueError(f'working 目录不存在: {working}')
    info = inspect_archive(archive_path)

    # ---------- 阶段 1：完整校验（只读，不写任何目标） ----------
    plan: list[tuple[zipfile.ZipInfo, str]] = []
    login_files = 0
    with zipfile.ZipFile(archive_path, 'r') as zf:
        for member in zf.infolist():
            if member.is_dir() or member.filename == MANIFEST_NAME:
                continue
            raw = Path(member.filename)
            if raw.is_absolute() or '..' in raw.parts:
                raise ValueError(f'导出包含非法路径，已中止导入: {member.filename!r}')
            canon = _canon_member(member.filename)
            canon_path = Path(canon)
            if canon_path.is_absolute() or '..' in canon_path.parts or not _in_allowed_dir(canon):
                raise ValueError(f'导出包成员不在允许目录内，已中止导入: {member.filename!r}')
            if _is_login_path(canon):
                login_files += 1
                if not include_login:
                    continue  # 调用方未确认登录态 → 跳过（不看包内标记）
            plan.append((member, canon))
    if progress:
        progress(f'校验通过，共 {len(plan)} 个文件待导入')

    # ---------- 阶段 2：先备份每个目标（失败则剔除，保持原文件不变） ----------
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    backup_root = working.parent / f'_userdata_backup_{stamp}'
    skipped: list[str] = []
    safe_plan: list[tuple[zipfile.ZipInfo, str]] = []
    for member, canon in plan:
        target = working / canon
        keeper = backup_root / canon
        if target.exists():
            try:
                keeper.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, keeper)
            except OSError as exc:
                # 备份失败 → 绝不覆盖原文件（否则原数据既没备份又被改写）
                skipped.append(f'{canon} (备份失败，原文件保持不变: {exc.strerror or exc})')
                continue
        safe_plan.append((member, canon))
    if progress:
        progress(f'已备份 {len(safe_plan)} 个目标，跳过 {len(skipped)} 个')

    # ---------- 阶段 3：写入（全部已校验 + 已备份） ----------
    # 每个文件先写同目录独占创建的唯一临时文件, 写完再 os.replace 替换; 中途 I/O
    # 错误只清理本次自己创建的临时文件、原文件字节保持不变, 也不会截断目录里
    # 已有的同名残留。
    files = 0
    with zipfile.ZipFile(archive_path, 'r') as zf:
        for member, canon in safe_plan:
            target = working / canon
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                with zf.open(member) as src, _staged_write(target, '.okww-tmp') as dst:
                    shutil.copyfileobj(src, dst)
                files += 1
            except OSError as exc:
                skipped.append(f'{canon} (写入失败: {exc.strerror or exc})')
    if progress:
        progress(f'已导入 {files} 个文件')
    return {
        'files': files,
        'backup': str(backup_root),
        'dirs': info['dirs'],
        'skipped': skipped,
        'login_files': login_files,
    }


def default_export_path(working: Path) -> Path:
    """给 UI 用的默认导出文件名（放桌面，带时间戳）。"""
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    desktop = Path.home() / 'Desktop'
    if not desktop.is_dir():
        desktop = Path.home()
    return desktop / f'okww-config-{stamp}.zip'
