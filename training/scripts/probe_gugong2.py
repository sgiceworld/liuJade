#!/usr/bin/env python3
"""
古玉鉴真 — 故宫数字文物库第二轮探测 (2026-12-01)

已知: POST /cultural/queryList (玉石器 5807 件, 182 页×32)。
本轮: (1) 捕获 queryList POST 请求体参数;
(2) 点击藏品卡片 → 挖详情 API + 大图 URL;
(3) 用 requests 试 centerImage 的 COS 大图变体。
证据落盘 scraped_data/_site_probe/gugong_20261201/round2/。
"""
import json
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(r'd:/liuJade/scraped_data/_site_probe/gugong_20261201/round2')
STATIC_RE = re.compile(r'\.(js|css|png|jpg|jpeg|gif|svg|ico|woff2?|ttf|map|mp4|mp3)(\?|$)', re.I)
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/125 Safari/537.36 JadeResearchBot/1.0')

captured = []


def on_response(resp):
    url = resp.url
    if STATIC_RE.search(url):
        return
    try:
        status = resp.status
    except Exception:
        status = -1
    ctype = ''
    try:
        ctype = resp.headers.get('content-type', '') or ''
    except Exception:
        pass
    body = ''
    if 'json' in ctype or 'text' in ctype or status != 200:
        try:
            body = resp.text()
        except Exception:
            body = ''
    post = ''
    try:
        if resp.request.method == 'POST':
            post = resp.request.post_data or ''
    except Exception:
        pass
    captured.append({'method': resp.request.method, 'url': url,
                     'status': status, 'ctype': ctype, 'post': post[:2000],
                     'body': body[:8000]})
    print(f'  [XHR] {resp.request.method} {status} {url[:120]}', flush=True)
    if post:
        print(f'        post: {post[:300]}', flush=True)


def main():
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True,
                                    args=['--proxy-server=direct://'])
        ctx = browser.new_context(user_agent=UA, viewport={'width': 1440, 'height': 900})
        page = ctx.new_page()
        page.on('response', on_response)

        page.goto('https://digicol.dpm.org.cn/', timeout=60000,
                  wait_until='domcontentloaded')
        page.wait_for_timeout(6000)

        # 点玉石器分类
        for sel in ('text=玉石器', 'a:has-text("玉石器")', 'li:has-text("玉石器")'):
            try:
                loc = page.locator(sel)
                if loc.count() > 0:
                    loc.first.click(timeout=6000)
                    print(f'  [+] clicked {sel}', flush=True)
                    break
            except Exception:
                continue
        page.wait_for_timeout(7000)

        # 点第一件藏品卡片 (白玉夔龙佩)
        try:
            loc = page.locator('a:has-text("白玉夔龙佩"), div:has-text("白玉夔龙佩")')
            if loc.count() > 0:
                loc.first.click(timeout=6000)
                print('  [+] clicked first item', flush=True)
        except Exception as e:
            print(f'  [!] click item 失败: {str(e)[:80]}', flush=True)
        page.wait_for_timeout(8000)

        # 详情页可能新开 tab
        for pg in ctx.pages:
            print(f'  [page] {pg.url[:140]}', flush=True)
        page.screenshot(path=str(OUT / 'detail.png'), full_page=False)

        with open(OUT / 'capture.jsonl', 'w', encoding='utf-8') as f:
            for c in captured:
                f.write(json.dumps(c, ensure_ascii=False) + '\n')
        (OUT / 'page.html').write_text(page.content(), encoding='utf-8')
        print(f'[*] 捕获 {len(captured)} 条, 已存 {OUT}', flush=True)
        browser.close()


if __name__ == '__main__':
    main()
