"""插件私有引擎命名空间（coco_src）——ok_coco_battle 的适配桥。

背景（为什么需要这个包）：
宿主 ok-ww 启动时已把 src.*（BaseCombatTask、BaseChar 等）导入并缓存进
sys.modules，之后插件才开始加载。原设计的 coco_finder 开关（meta_path 按
settings.json 决定 src.* 由镜像还是宿主提供）拿不到已被缓存的宿主模块，
镜像里 coco 版的 BaseCombatTask（TeamChangedException 等异常）永远加载不到，
插件任务 import 必然失败。

本包把 coco 引擎镜像以独立的顶层名 `coco_src` 提供，插件全部代码统一走
coco_src.*：镜像优先（coco 引擎），宿主 src 兜底（镜像缺的文件，如
src/char/Aalto.py 这类宿主独有的角色）。与宿主 src.* 完全隔离：
- 宿主任务继续用宿主 src，行为零改动；
- 插件任务/页签稳定拿到 coco 引擎，不依赖导入顺序与开关时机；
- 不改动宿主任何文件。

manifest 任务经宿主 import_plugin_class 以 `_ok_plugin_<hash>.coco_src.*`
加载，为与页签的 `from coco_src... import` 拿到同一个类对象
（TaskExecutor.get_task_by_class 按 (cls.__module__, __qualname__) 匹配），
本包把 manifest 声明的任务模块预导入后注册到两个模块名下。
"""
import importlib
import importlib.machinery
import importlib.util
import json
import sys
from pathlib import Path

_PLUGIN = Path(__file__).resolve().parent.parent   # ok_coco_battle/
_MIRROR = _PLUGIN / 'src_mirror' / 'src'           # coco 引擎镜像（优先）
_HOST = _PLUGIN.parent.parent / 'src'              # 宿主 working/src（兜底）

# 搜索路径：镜像在前（coco 引擎生效），宿主目录兜底（镜像缺的文件回落宿主原版）
__path__ = [str(_MIRROR)]
if _HOST.is_dir():
    __path__.append(str(_HOST))


class _CocoSrcFinder:
    """coco_src.* 统一解析：镜像优先，宿主原版兜底（含任意层级的包）。"""

    @staticmethod
    def find_spec(fullname, path=None, target=None):
        if not fullname.startswith('coco_src.'):
            return None
        rel = fullname[len('coco_src.'):].replace('.', '/')
        file_spec = None
        search = []
        for root in (_MIRROR, _HOST):
            candidate = root / rel
            pkg_init = candidate / '__init__.py'
            mod_file = candidate.with_suffix('.py') if candidate.suffix != '.py' else candidate
            if pkg_init.is_file() or candidate.is_dir():
                search.append(str(candidate))
                if file_spec is None and pkg_init.is_file():
                    file_spec = pkg_init
            elif mod_file.is_file() and file_spec is None:
                file_spec = mod_file
        if not search and file_spec is None:
            return None
        if file_spec is not None:
            spec = importlib.util.spec_from_file_location(fullname, file_spec)
        else:
            spec = importlib.machinery.ModuleSpec(fullname, None, is_package=True)
        if search:
            spec.submodule_search_locations = search
        return spec


def _install_finder():
    if not any(type(f).__name__ == '_CocoSrcFinder' for f in sys.meta_path):
        sys.meta_path.insert(0, _CocoSrcFinder())


_install_finder()

# 让顶层名 `coco_src` 也解析到本模块，插件代码的 from coco_src... 与
# namespace 加载共享同一棵模块树。
sys.modules.setdefault('coco_src', sys.modules[__name__])


def _register_manifest_tasks():
    """把 manifest 声明的任务模块在 namespace 与顶层两个名字下指向同一模块。"""
    try:
        manifest = json.loads((_PLUGIN / 'manifest.json').read_text(encoding='utf-8'))
    except Exception:
        return
    for entry in manifest.get('tasks', []) or []:
        mod_path = entry[0] if isinstance(entry, (list, tuple)) else entry
        if not isinstance(mod_path, str) or not mod_path.startswith('coco_src.'):
            continue
        rest = mod_path[len('coco_src.'):]
        try:
            module = importlib.import_module(mod_path)
        except Exception:
            continue
        parts = rest.split('.')
        for i in range(1, len(parts) + 1):
            sub = '.'.join(parts[:i])
            try:
                sys.modules.setdefault(f'{__name__}.{sub}', sys.modules['coco_src.' + sub])
            except KeyError:
                pass


_register_manifest_tasks()
