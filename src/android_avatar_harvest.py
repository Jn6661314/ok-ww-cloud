"""手机投屏: 给「所有角色」排一轮编队, 把每个人的头像模板采集进库。

## 为什么需要"排批"

手游队伍栏只画**待命**的头像, 当前出战角色的头像被收起 —— 想采某个人的头像,
他必须处于待命位。所以一组 3 人的队伍天然能覆盖 3 个人, 但要**采三次**:
每换一个人出战, 就换一批人露在队伍栏上。这就是"轮编队"的单位:
一批 3 人 -> 3 步 -> 每步采 2 张 -> 一批采到 6 张(每人 2 张, 姿态/背景各不同)。

## 为什么采集时不用识别结果当标签

历史教训写在 ``android_learn_visible_avatars`` 里: 用"自己认出来的名字"当标签去
学, 认错了就把错标签反复写回库, 头像越学越不准(self-echo)。这里反过来:
**编队是脚本自己排的, 谁是第几号位是已知的**, 所以标签直接取计划, 识别只用来
做一次"对得上/对不上"的核对 —— 对不上说明编队顺序没照计划设, 这一步跳过不学。

## 进度

``configs/phone_avatar_harvest.json`` 记每个人采到几张、什么时候采的, 支持断点
续采: 下次跑会自动跳过已经采够的人, 从没采的继续。
"""

import json
import os
import time

DEFAULT_PROGRESS_PATH = os.path.join('configs', 'phone_avatar_harvest.json')
TEAM_SIZE = 3
# 每人采满这么多张就算完成(两张能覆盖不同姿态/不同背景, 又不至于把库撑爆;
# 模板库本身还有 MAX_VARIANTS=4 的上限)。
TARGET_SHOTS = 2
# 计划标签和画面识别结果对不上时的宽容度: 识别分低于这个值就不算"矛盾",
# 因为低分本来就是"没认出来", 不是"认成了别人"。
CONTRADICT_LOW = 0.52


def _plain_name(name):
    """把 Labels 枚举/别名压成库里用的规范化名(``char_anna``); 认得就用它的实现。"""
    if name is None:
        return None
    try:
        from src import android_team_avatars as ava
        normalized = ava.norm_char_name(name)
        if normalized:
            return normalized
    except Exception:
        pass
    text = str(getattr(name, 'value', name))
    for prefix in ('Labels.', 'labels.'):
        if text.startswith(prefix):
            text = text[len(prefix):]
    return text or None


def roster(task=None):
    """全部角色(规范化名, 去重)。优先用 CharFactory 的注册表。"""
    names = []
    try:
        from src.char.CharFactory import char_dict
        for info in (char_dict or {}).values():
            canonical = _plain_name((info or {}).get('canonical_name'))
            if canonical and canonical not in names:
                names.append(canonical)
    except Exception:
        pass
    if not names and task is not None:
        try:
            names = [_plain_name(name) for name in (task.android_configured_team() or [])]
            names = [name for name in names if name]
        except Exception:
            names = []
    return names


def plan_batches(names, size=TEAM_SIZE, target_shots=TARGET_SHOTS):
    """把角色排成一批批 3 人队, 每批给出"谁出战/采谁"的步骤。

    ``names`` 里每个人都会出现在某一批里, 且在批内既是待命(被采)也是出战
    (换位后让另外两人露出来)。人数不是 3 的整数倍时最后一批可以少于 3 人。
    """
    names = [str(name) for name in (names or []) if name]
    # 去重但保序
    seen = []
    for name in names:
        if name not in seen:
            seen.append(name)
    batches = []
    for start in range(0, len(seen), size):
        members = seen[start:start + size]
        steps = []
        for index, on_field in enumerate(members):
            standby = [name for name in members if name != on_field]
            steps.append({'on_field': on_field, 'standby': standby})
        batches.append({'members': members,
                        'steps': steps,
                        # 每人被采几次 = 他不在出战位的步骤数
                        'shots_per_member': max(1, len(members) - 1) if len(members) > 1 else 1,
                        'target_shots': target_shots})
    return batches


def describe_plan(batches, progress=None, labeler=None):
    """计划写成中文清单, 直接打给用户看。``labeler`` 负责把规范名换成中文名。"""
    label = labeler or (lambda name: name)
    lines = []
    for index, batch in enumerate(batches):
        done = 0
        if progress is not None:
            done = sum(1 for name in batch['members'] if progress.done(name))
        head = f"第 {index + 1}/{len(batches)} 批: " + ' / '.join(label(name) for name in batch['members'])
        if progress is not None:
            head += f"  ({done}/{len(batch['members'])} 人已采满)"
        lines.append(head)
        for step_index, step in enumerate(batch['steps']):
            standby = '、'.join(label(name) for name in step['standby']) or '(无)'
            lines.append(f"    步骤 {step_index + 1}/{len(batch['steps'])}: "
                         f"让 {label(step['on_field'])} 出战, 待命位 {standby}")
    if not batches:
        lines.append('没有可采的角色(角色表为空)')
    return '\n'.join(lines)


class HarvestProgress(object):
    """采集进度: 谁采了几张、什么时候。文件坏了就当没采过, 不让它挡住采集。"""

    def __init__(self, path=None, shots=None):
        self.path = path or DEFAULT_PROGRESS_PATH
        self.shots = dict(shots or {})
        if shots is None:
            self.load()

    def load(self):
        try:
            with open(self.path, 'r', encoding='utf-8') as f:
                raw = json.load(f)
        except Exception:
            return self
        entries = raw.get('chars') if isinstance(raw, dict) else None
        self.shots = {str(k): dict(v or {}) for k, v in (entries or {}).items()
                      if isinstance(v, dict)}
        return self

    def save(self):
        try:
            folder = os.path.dirname(self.path)
            if folder and not os.path.isdir(folder):
                os.makedirs(folder, exist_ok=True)
            with open(self.path, 'w', encoding='utf-8') as f:
                json.dump({'updated': time.strftime('%Y-%m-%d %H:%M:%S'),
                           'chars': self.shots}, f, ensure_ascii=False, indent=2)
            return True
        except Exception:
            return False

    def mark(self, name, score=None, source='harvest'):
        entry = self.shots.setdefault(str(name), {'count': 0})
        entry['count'] = int(entry.get('count') or 0) + 1
        entry['score'] = round(float(score or 0), 3)
        entry['source'] = source
        entry['at'] = time.strftime('%Y-%m-%d %H:%M:%S')
        return entry

    def count(self, name):
        return int((self.shots.get(str(name)) or {}).get('count') or 0)

    def done(self, name, target_shots=TARGET_SHOTS):
        return self.count(name) >= target_shots

    def coverage(self, names):
        names = [str(name) for name in (names or [])]
        if not names:
            return 0.0
        return sum(1 for name in names if self.done(name)) / float(len(names))


class HarvestSession(object):
    """按计划推进的一次采集会话: 只负责"这一步该采谁""这帧能不能入库"。"""

    def __init__(self, batches, progress=None, store=None, reader=None,
                 target_shots=TARGET_SHOTS, labeler=None):
        self.batches = list(batches or [])
        self.progress = progress or HarvestProgress()
        self.store = store
        self.reader = reader  # (frame) -> slots, 缺省用 ava.read_team 的调用方注入
        self.target_shots = target_shots
        self.labeler = labeler or (lambda name: name)

    def label(self, name):
        try:
            return self.labeler(name) or name
        except Exception:
            return name

    # ---- 计划推进 ---------------------------------------------------------
    def pending_steps(self):
        """还差人的步骤(按计划顺序); 每人采够 target_shots 就整体收工。"""
        out = []
        for batch_index, batch in enumerate(self.batches):
            for step_index, step in enumerate(batch['steps']):
                if not step['standby']:
                    continue
                if all(self.progress.count(name) >= self.target_shots
                       for name in batch['members']):
                    continue
                out.append({'batch_index': batch_index,
                            'batch_total': len(self.batches),
                            'step_index': step_index,
                            'step_total': len(batch['steps']),
                            'on_field': step['on_field'],
                            'standby': list(step['standby'])})
        return out

    def next_step(self):
        steps = self.pending_steps()
        return steps[0] if steps else None

    def finish(self):
        return self.next_step() is None

    def describe_step(self, step=None):
        step = step or self.next_step()
        if step is None:
            return '采集完成: 计划里的角色都采满了'
        standby = '、'.join(self.label(name) for name in step['standby'])
        return (f"第 {step['batch_index'] + 1}/{step['batch_total']} 批 · "
                f"步骤 {step['step_index'] + 1}/{step['step_total']}: "
                f"请让 {self.label(step['on_field'])} 出战(待命位应显示 {standby})")

    def coverage_text(self):
        names = [name for batch in self.batches for name in batch['members']]
        done = [name for name in names if self.progress.done(name, self.target_shots)]
        return f'已采满 {len(done)}/{len(names)} 人'

    # ---- 一帧的入库 -------------------------------------------------------
    def label_slots(self, slots, step=None):
        """按计划顺序给槽位贴标签; 对不上就返回 (None, 原因) 而不是硬贴。

        这一步是整个采集的关键: 标签来自计划(编队是我们自己排的), 识别只做核对。
        画面识别出**另一个**高置信名字 => 说明队伍栏里的人不是计划里的, 直接放弃;
        识别不出来或分数低 => 正常, 因为没采过的角色本来就没有模板。
        """
        step = step or self.next_step()
        if step is None:
            return None, '没有待采步骤'
        slots = list(slots or [])
        if not slots:
            return None, '队伍栏没有槽位'
        if len(slots) != len(step['standby']):
            return None, (f"槽位 {len(slots)} 个, 计划待命 {len(step['standby'])} 人, "
                          '编队可能没照计划设')
        try:
            from src import android_team_avatars as ava
        except Exception:
            ava = None
        labeled = []
        for slot, name in zip(slots, step['standby']):
            seen = None
            score = 0.0
            if ava is not None:
                seen = ava.norm_char_name(slot.get('name'))
                score = float(slot.get('score') or 0)
            expected = ava.norm_char_name(name) if ava is not None else name
            if seen and score >= CONTRADICT_LOW and seen != expected:
                return None, (f'第 {len(labeled) + 1} 个槽位认出来是 {seen}({score:.2f}), '
                              f'计划里应该是 {expected}, 这一步跳过')
            labeled.append({'slot': slot, 'name': name, 'score': score})
        return labeled, 'ok'

    def capture(self, frame, slots, step=None):
        """把这一帧里计划内的待命头像入库, 返回 (学了几个, 说明)。"""
        labeled, reason = self.label_slots(slots, step)
        if labeled is None:
            return 0, reason
        from src import android_team_avatars as ava
        saved = 0
        for item in labeled:
            bar = (item['slot'] or {}).get('bar')
            if bar is None:
                continue
            try:
                path = ava.learn_slot(frame, bar, item['name'], self.store)
            except Exception as e:
                return saved, f"存 {item['name']} 失败: {e}"
            if path:
                saved += 1
                self.progress.mark(item['name'], item['score'])
        if saved:
            self.progress.save()
        return saved, f'入库 {saved}/{len(labeled)} 张'


def _demo():
    """命令行: 打印完整采集计划(不需要连设备)。"""
    batches = plan_batches(roster())
    progress = HarvestProgress()
    print(f'角色总数: {sum(len(batch["members"]) for batch in batches)} 人, '
          f'编队批数: {len(batches)}')
    print(describe_plan(batches, progress))


def _parse_coverage(names):
    progress = HarvestProgress()
    print(f'覆盖率: {progress.coverage(names) * 100:.0f}%')


if __name__ == '__main__':
    _demo()
