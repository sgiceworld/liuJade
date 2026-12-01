"""
古玉鉴真 — 大英博物馆 (british_museum) 爬虫

2026-11-28 侦察 (证据 scraped_data/_site_probe/bm_search.html 等):
- 全站 Cloudflare WAF: requests/无头 Chromium 均 403 或卡 JS 挑战,
  有头 Chromium 秒过 (TLS 指纹判定); 页面为服务端渲染静态 HTML
- 搜索: /collection/search?keyword=jade → 2165 条, 100/页,
  分页 ?keyword=jade&page=N (0 起, 22 页); 结果卡含 Production
  place (Made in: China) → 本地过滤中国玉器
- 详情: /collection/object/{slug} 静态页, h1 题名 + dt/dd 字段
  (Object Type/Museum number/Description/Cultures/periods/
  Production date/Findspot/Materials/Dimensions)
- 图: media.britishmuseum.org 免 WAF 可直连, mid_XXXX_001.jpg
  (1000px 级, max_ 变体 404 不存在)
- 代理: HTML 页走 Playwright 系统代理 (Clash); 图走 requests 显式
  proxies (海外站直连不通, 2026-11 记忆)
- item_id: bm_{slug} (无碰撞)
"""

import json
import random
import re
import time
from datetime import datetime
from typing import Dict, List, Optional
from urllib.parse import urljoin

import requests

from ...base import BaseJadeSpider
from ...era_map import map_era, map_material

BM_BASE = 'https://www.britishmuseum.org'
# 组合词 AND 搜索 (1281 条/13 页 vs 单 jade 2165/22 页, 2026-11-28 实测)
SEARCH_TPL = BM_BASE + '/collection/search?keyword=jade%20china&page={page}'
PAGE_SIZE = 100
PROXY = {'http': 'http://127.0.0.1:7890', 'https': 'http://127.0.0.1:7890'}

# 结果卡: 链接 + Made in 地点
RESULT_RE = re.compile(
    r'<article class="teaser[^"]*">(.*?)</article>', re.S)
LINK_RE = re.compile(r'href="(/collection/object/[^"]+)"')
PLACE_RE = re.compile(
    r'<span class="vprefix">(Made in|Found/Acquired):</span>\s*'
    r'<span class="vterm">([^<]+)</span>')

# 详情字段: <dt>..</dt> 后跟 <dd>..</dd> (含嵌套 span)
FIELD_RE = re.compile(
    r'<dt[^>]*>\s*(.*?)\s*</dt>\s*<dd[^>]*>(.*?)</dd>', re.S)
IMG_RE = re.compile(r'https://media\.britishmuseum\.org/[^\s"\'\\<]+\.(?:jpg|jpeg|png)', re.I)


def _strip_tags(s: str) -> str:
    s = re.sub(r'<[^>]+>', ' ', s)
    s = s.replace('&nbsp;', ' ').replace('&amp;', '&')
    return re.sub(r'\s+', ' ', s).strip()


class BritishMuseumSpider(BaseJadeSpider):
    """大英博物馆中国玉器爬虫 (WAF 站: Playwright 有头 + requests 图)。"""

    def __init__(self, config=None):
        super().__init__(
            name='british_museum',
            museum_name='The British Museum',
            museum_name_cn='大英博物馆',
            base_url=BM_BASE,
            config=config,
        )
        # 图下载走 Clash 显式代理 (海外直连不通)
        self.session.proxies = dict(PROXY)
        self.session.trust_env = False
        self._records: Dict[str, Dict] = {}
        self._pw = None          # playwright 实例
        self._browser = None     # 有头 Chromium (WAF 需要)
        self._remaining = 0      # 详情页剩余计数 (最后一件时关浏览器)

    # ── Playwright ──

    def _ensure_browser(self):
        if self._browser is not None:
            return
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        # 有头: WAF TLS 指纹判定, 无头被卡 JS 挑战 (2026-11-28 实测);
        # context 每次抓取新建 (2026-11-30 教训: 降级绑 session 指纹)
        self._browser = self._pw.chromium.launch(headless=False)

    def _fetch_html(self, url: str, timeout_ms: int = 60000,
                    retries: int = 3, backoff: int = 45) -> str:
        """有头浏览器抓 HTML。

        关键教训 (2026-11-30 实测): Cloudflare 降级 (SSR 无
        <article>) 绑定**浏览器上下文/session 指纹**而非 IP ——
        同一 context 第 2 页起必降级, 每页新建 context 全过。
        故每次抓取用全新 context, 用完即关。
        """
        for attempt in range(retries):
            ctx = self._browser.new_context(
                viewport={'width': 1000, 'height': 800})
            page = ctx.new_page()
            try:
                page.goto(url, timeout=timeout_ms,
                          wait_until='domcontentloaded')
                passed = False
                for _ in range(20):
                    if 'moment' not in page.title():
                        passed = True
                        break
                    page.wait_for_timeout(4000)
                if passed:
                    time.sleep(6)
                    content = page.content()
                    if '<article' in content \
                            or 'media.britishmuseum.org' in content \
                            or '<dt' in content:
                        return content
                    print(f"    ⚠ BM 页面降级, {backoff}s 后重试 {url[:80]}")
                else:
                    print(f"    ⚠ BM 挑战未通过, {backoff}s 后重试 {url[:80]}")
            except Exception as e:
                print(f"    ⚠ BM goto 失败 ({type(e).__name__}): {str(e)[:60]}, {backoff}s 后重试")
            finally:
                ctx.close()
            time.sleep(backoff)
        raise RuntimeError(f"british_museum: {retries} 次尝试仍失败: {url[:80]}")

    def _close_browser(self):
        if self._browser:
            try:
                self._browser.close()
            except Exception:
                pass
        if self._pw:
            try:
                self._pw.stop()
            except Exception:
                pass
        self._browser = self._page = self._pw = None

    # ── 发现 ──

    def discover_items(self) -> List[Dict]:
        self._ensure_browser()
        out: List[Dict] = []
        page = 0
        while True:
            url = SEARCH_TPL.format(page=page)
            html = self._fetch_html(url)
            blocks = RESULT_RE.findall(html)
            if not blocks:
                break
            for blk in blocks:
                lm = LINK_RE.search(blk)
                if not lm:
                    continue
                slug = lm.group(1).rsplit('/', 1)[-1]
                # Made in / Found/Acquired 是否 China
                is_china = any(
                    'china' in m.group(2).lower()
                    for m in PLACE_RE.finditer(blk))
                if not is_china:
                    continue
                item_id = f'bm_{slug}'
                if item_id in self._records:
                    continue
                self._records[item_id] = {'slug': slug}
                out.append({
                    'item_id': item_id,
                    'title': '',
                    'era': '',
                    'detail_url': BM_BASE + lm.group(1),
                })
            print(f"[british_museum] 搜索第 {page + 1} 页, 累计中国候选 {len(self._records)}")
            if len(blocks) < PAGE_SIZE or page >= 30:
                break
            page += 1
            time.sleep(random.uniform(35, 50))  # Cloudflare 限流教训: 必须慢
        self._remaining = len(out)
        print(f"[british_museum] 共 {len(out)} 件中国玉器候选")
        return out

    # ── 详情 ──

    def parse_detail(self, detail_url: str) -> Dict:
        # 详情页同样慢速 (Cloudflare 限流教训)
        time.sleep(random.uniform(25, 40))
        m = re.search(r'/collection/object/([^/\s]+)', detail_url or '')
        item_id = f'bm_{m.group(1)}' if m else ''
        self._remaining -= 1
        try:
            html = self._fetch_html(detail_url)
        except RuntimeError as e:
            print(f"    ⚠ {e}")
            if self._remaining <= 0:
                self._close_browser()
            return {'item_id': item_id, 'title': '', 'image_urls': [],
                    'skip_reason': 'WAF 拦截'}

        fields: Dict[str, str] = {}
        for fm in FIELD_RE.finditer(html):
            key = _strip_tags(fm.group(1)).lower()
            val = _strip_tags(fm.group(2))
            if key and val and key not in fields:
                fields[key] = val

        tm = re.search(r'<h1[^>]*>(.*?)</h1>', html, re.S)
        title = _strip_tags(tm.group(1)) if tm else fields.get('title', '')

        imgs: List[str] = []
        for u in IMG_RE.findall(html):
            if u not in imgs:
                imgs.append(u)
        if not imgs:
            if self._remaining <= 0:
                self._close_browser()
            return {'item_id': item_id, 'title': title, 'image_urls': [],
                    'skip_reason': 'no image'}

        era_text = ' '.join(x for x in (
            fields.get('cultures/periods', ''),
            fields.get('production date', '')) if x)
        era_result = map_era(era_text)
        material_raw = ' '.join(x for x in (
            fields.get('materials', ''), fields.get('description', '')[:200]) if x)
        dims_raw = fields.get('dimensions', '')
        desc = fields.get('description', '')
        extra = {
            'title': title,
            'material_raw': material_raw,
            'dimensions_raw': dims_raw,
            'page_url': detail_url,
            'accession_number': fields.get('museum number', ''),
            'culture': '中国',
            'era_raw': era_text[:150],
            'object_type': fields.get('object type', ''),
            'findspot': fields.get('findspot', ''),
            'license': '大英博物馆馆藏图片 (CC BY-NC-SA 4.0, 学术研究使用)',
        }
        if era_result:
            extra['era_mapped_code'] = era_result[0]
            extra['era_mapped_name'] = era_result[1]
        else:
            extra['era_mapped_code'] = None
            extra['era_mapped_name'] = None

        if self._remaining <= 0:
            self._close_browser()

        return {
            'item_id': item_id,
            'title': title,
            'era': era_text[:150],
            'description': desc,
            'material': map_material(material_raw),
            'dimensions': dims_raw,
            'source': '大英博物馆',
            'image_groups': [imgs],
            'extra_metadata': extra,
        }
