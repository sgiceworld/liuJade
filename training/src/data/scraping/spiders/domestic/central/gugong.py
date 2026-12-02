"""
古玉鉴真 — 故宫数字文物库 (gugong) 爬虫

2026-12-01 侦察 (证据 scraped_data/_site_probe/gugong_20261201/):
- 2026-09-28 曾全站 HTTPError; 今日首页恢复, 旧 /collection/jade/ 404,
  真身在 https://digicol.dpm.org.cn/ (首页「数字文物库」入口)
- 列表 API: POST /cultural/queryList {"page":N,"categoryList":["21"]}
  (21=玉石器) → 5807 件 / 182 页 × 32; 行含 uuid/name/culturalRelicNo/
  dynastyName(中文时代)/hasImage/centerImage(425px)/suggest* 字段
- 详情: GET /cultural/detail?id={uuid} 只有 Number/Category/Period/Color
  (无尺寸描述), 无需请求; 图列表 GET /cultural/listCulturalImage?id={uuid}
  返回 HTML 片段, 内 img.img-high 为 800px 原图 (799×673 实测)
- 全分辨率大图为瓦片金字塔 (iView 查看器, image-bundle/{level}/{x}_{y}.png),
  逐件重建不划算 → 采用 800px 图
- 图源 COS 域 shuziwenwu-1259446244.cos.ap-beijing.myqcloud.com 公开直下
- robots.txt 404 → 允许; 国内站强制直连 (系统代理指 Clash 时 Playwright
  探测需 --proxy-server=direct://, 本爬虫纯 requests 不受影响)
- item_id: gugong_{uuid} (无碰撞)
"""

import json
import re
from datetime import datetime
from typing import Dict, List, Optional
from urllib.parse import urljoin, urlparse

import requests

from ...base import BaseJadeSpider
from ...era_map import map_era_zh, is_approx_era_zh, map_material_zh

GUGO_BASE = 'https://digicol.dpm.org.cn'
QUERY_API = GUGO_BASE + '/cultural/queryList'
IMG_LIST_API = GUGO_BASE + '/cultural/listCulturalImage'
JADE_CATEGORY = '21'          # 玉石器
PAGE_SIZE = 32

# 名称玉系关键词 / 假阳性 / 石质非玉 (shanghai 同款过滤)
JADE_TITLE_RE = re.compile(r'玉|翡翠|玛瑙|水晶|琥珀|绿松石|瑪瑙')
FAKE_TITLE_RE = re.compile(r'玉壶春|汉白玉|玻璃|琉璃')
NON_JADE_NAME_RE = re.compile(r'寿山|青田|珊瑚|珍珠|石')

# listCulturalImage 片段: 横/方图 class="img-high", 长条图 class="img-long"
# (2026-12-02 教训: 只认 img-high 漏掉 243 件 img-long 长图)
IMG_HIGH_RE = re.compile(
    r'<img[^>]*\bclass="[^"]*img-(?:high|long)[^"]*"[^>]*>', re.I)
SRC_RE = re.compile(r'\bsrc="([^"]+)"', re.I)


class GugongSpider(BaseJadeSpider):
    """故宫数字文物库玉器爬虫 (queryList API + listCulturalImage 800px 图)。"""

    def __init__(self, config=None):
        super().__init__(
            name='gugong',
            museum_name='The Palace Museum',
            museum_name_cn='故宫博物院',
            base_url=GUGO_BASE,
            config=config,
        )
        # 国内站强制直连 (2026-11-23 教训: HTTPS_PROXY 残留致 ProxyError)
        self.session.trust_env = False
        self._records: Dict[str, Dict] = {}

    # ── POST 版 base.get() (列表 API 只认 POST; shanghai/sanxingdui 同款) ──

    def post(self, url: str, **kwargs) -> requests.Response:
        host = urlparse(url).netloc
        if host not in self.robots_cache and not self.check_robots(host):
            raise RuntimeError(f"{self.name}: robots.txt 禁止访问 {host}")
        self._respect_rate_limit(host)
        kwargs.setdefault('timeout', self.config.REQUEST_TIMEOUT)
        for attempt in (1, 2):
            try:
                response = self.session.post(url, **kwargs)
                self.request_count += 1
                key = f"{host}|{datetime.now().strftime('%Y-%m-%d')}"
                self.request_counts[key] = self.request_counts.get(key, 0) + 1
                response.raise_for_status()
                return response
            except (requests.ConnectionError,
                    requests.exceptions.ChunkedEncodingError,
                    requests.exceptions.ReadTimeout) as e:
                if attempt == 2:
                    raise
                print(f"    ⚠ 连接错误重试 ({host}): {type(e).__name__}")
                self._respect_rate_limit(host)

    # ── 发现 ──

    def discover_items(self) -> List[Dict]:
        out: List[Dict] = []
        page = 1
        total = None
        hard_cap = 250  # 防死循环 (182 页 × 32 = 5824, 留余量)
        while page <= hard_cap:
            try:
                resp = self.post(QUERY_API, json={
                    'page': page, 'categoryList': [JADE_CATEGORY]})
                d = resp.json()
            except (requests.RequestException, ValueError):
                print(f"[gugong] 第 {page} 页请求失败, 本轮收尾 (下轮补)")
                break
            # 注意: queryList 响应无 code 字段 (categoryList 才有),
            # 判空直接看 rows
            total = d.get('recordcount', total)
            rows = d.get('rows') or []
            if not rows:
                break
            for it in rows:
                uuid = (it.get('uuid') or '').strip()
                name = (it.get('name') or '').strip()
                if not uuid or not name:
                    continue
                # 名称玉系关键词 (滤假阳性); 否则类别=玉石器 且无石/珊瑚等
                is_jade = bool(JADE_TITLE_RE.search(name)
                               and not FAKE_TITLE_RE.search(name))
                if not is_jade and not NON_JADE_NAME_RE.search(name):
                    is_jade = True
                if not is_jade:
                    continue
                item_id = f'gugong_{uuid}'
                if item_id in self._records:
                    continue
                self._records[item_id] = it
                out.append({
                    'item_id': item_id,
                    'title': name,
                    'era': (it.get('dynastyName') or '').strip(),
                    'detail_url': f'gugong://{uuid}',
                })
            page += 1
            pagecount = d.get('pagecount') or 0
            if pagecount and page > pagecount:
                break
        print(f"[gugong] 玉石器 {total} 件遍历 {page - 1} 页, 命中 {len(out)} 件")
        return out

    # ── 详情 (列表全字段; 仅多一次 800px 图列表请求) ──

    def parse_detail(self, detail_url: str) -> Dict:
        m = re.search(r'gugong://([0-9a-f-]+)', detail_url or '')
        item_id = f'gugong_{m.group(1)}' if m else ''
        rec = self._records.get(item_id) or {}
        title = (rec.get('name') or '').strip()
        era_text = (rec.get('dynastyName') or '').strip()
        code = (rec.get('culturalRelicNo') or '').strip()
        center = (rec.get('centerImage') or '').strip()
        uuid = (rec.get('uuid') or '').strip()

        # 800px 原图: listCulturalImage HTML 片段
        big = []
        if uuid:
            try:
                frag = self.get(IMG_LIST_API, params={'id': uuid}).text
                for tag in IMG_HIGH_RE.findall(frag):
                    sm = SRC_RE.search(tag)
                    if sm:
                        u = sm.group(1).strip()
                        if u not in big:
                            big.append(u)
            except requests.HTTPError as e:
                print(f"    ⚠ gugong 图列表 HTTP {e.response.status_code}: {uuid}")
            except requests.RequestException as e:
                # 连接级错误 → 暂不处理, 下轮重试
                return {'item_id': item_id, 'title': title, 'image_urls': [],
                        'skip_reason': '网络错误'}

        # 800px 大图优先; center(425px 同图缩略) 仅无大图时兜底
        # (2026-12-02: 同时下双份冗余缩略图使 COS 配额翻倍, 改为互斥)
        groups = []
        if big:
            groups.append(big)
        elif center:
            groups.append([center])
        if not groups:
            return {'item_id': item_id, 'title': title, 'image_urls': [],
                    'skip_reason': 'no image'}

        era_raw = era_text
        era_result = map_era_zh(era_raw)
        material_raw = title
        extra = {
            'title': title,
            'material_raw': material_raw,
            'dimensions_raw': '',
            'page_url': f'{GUGO_BASE}/cultural/detail?id={uuid}',
            'accession_number': code,
            'culture': '中国',
            'era_raw': era_raw[:150],
            'category': '玉石器',
            'license': '©The Palace Museum 数字文物库图片 (学术研究使用)',
        }
        if era_result:
            extra['era_mapped_code'] = era_result[0]
            extra['era_mapped_name'] = era_result[1]
            if is_approx_era_zh(era_raw):
                extra['era_approx'] = True
        else:
            extra['era_mapped_code'] = None
            extra['era_mapped_name'] = None

        return {
            'item_id': item_id,
            'title': title,
            'era': era_raw[:150],
            'description': '',
            'material': map_material_zh(material_raw),
            'dimensions': '',
            'source': '故宫博物院',
            'image_groups': groups,
            'extra_metadata': extra,
        }
