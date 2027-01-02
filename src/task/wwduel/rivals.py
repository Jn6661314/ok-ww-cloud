"""Activity map order (4.0, ListId/SortIndex), with unique names for OCR."""
import re
import unicodedata
from dataclasses import dataclass

# Each row is name, recommended level, hard difficulty if present.
# The last entry of each page is the ranked challenge.
_PAGES = (
    (("米米",1,4), ("塞维尼",1,4), ("怀亚特",2,5), ("艾莉盖特",2,0)),
    (("马仪",2,5), ("迪伦",2,5), ("威吉老妈",3,6), ("布里吉特",3,0)),
    (("文森特琼斯",3,6), ("杰西卡",3,6), ("德雷斯",4,7), ("文崔斯",3,6), ("安布罗司",4,0)),
    (("布朗特",4,7), ("荒野行者",4,7), ("弗朗索瓦兹",4,7), ("乌鸫",5,8), ("热心的机械师",4,7), ("逆刃",4,7), ("布兰登",5,0)),
    (("淘金客猎手",5,8), ("雷迪欧",5,8), ("灰脚",5,8), ("认真的淘金客",5,8), ("芙蕾雅",6,0), ("锯齿",5,8), ("乔伊斯",6,0)),
    (("活泼的淘金客",6,0), ("群山",6,0), ("沉默的男人",6,0), ("格里宾",6,0), ("短刀",7,0), ("耶格尔",6,0), ("梅尔",6,0), ("华宴侍者",7,0)),
    (("精明的女士",7,0), ("乔瓦娜",7,0), ("贝拉克",7,0), ("米耶尔",7,0), ("塔希娅",7,0), ("威吉老爹",7,0), ("憨厚的淘金客",7,0), ("曼弗雷德",8,0)),
)
BOSSES = tuple(row[-1][0] for row in _PAGES)

@dataclass(frozen=True)
class Rival:
    name: str
    page: int
    row: int
    level: int
    hard: int

    @property
    def main(self):
        return self.name in BOSSES

    @property
    def normal(self):
        return '挑战赛' if self.main else '简单'

ROSTER = {name: Rival(name, p, i, level, hard)
          for p, rows in enumerate(_PAGES, 1)
          for i, (name, level, hard) in enumerate(rows)}
PAGES = {n: tuple(r for r in ROSTER.values() if r.page == n) for n in range(1, 8)}
_ALIASES = {
    '巧手': '塞维尼', '瘦子': '怀亚特', '艾利盖特': '艾莉盖特',
    '绝境反击': '布里吉特', '安布罗斯': '安布罗司', '文森特': '文森特琼斯',
    '十分钟快修': '德雷斯', '磐石': '布朗特', '弗朗索瓦': '弗朗索瓦兹',
    '热心机械师': '热心的机械师', '追猎命运': '布兰登', '乱投一气': '乔伊斯',
    '致命精准': '芙蕾雅', '开心的雷迪': '雷迪欧', '乌鸠': '乌鸫',
    '鸟鸫': '乌鸫', '乌鸦': '乌鸫', '齿轮': '耶格尔', '华宴待者': '华宴侍者',
}
_TOKENS = {**{name:name for name in ROSTER}, **_ALIASES}

def clean(s):
    return re.sub(r'[^\u4e00-\u9fffA-Za-z0-9]', '', unicodedata.normalize('NFKC', s or ''))

def match_name(text):
    """A short name needs a positive exact match. Never guess between NPCs."""
    line = clean(text)
    if len(line) < 2 or len(line) > 22:
        return ''
    values = {full for word, full in _TOKENS.items() if word in line}
    return next(iter(values)) if len(values) == 1 else ''


def route():
    """Compatibility entry for consumers of the original roster module."""
    from .plan import route as ordered
    return ordered()
