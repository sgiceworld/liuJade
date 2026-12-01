#!/usr/bin/env python3
"""
古玉鉴真 — 故宫数字文物库第四轮探测 (2026-12-01)

本轮: 详情页点「大图/放大」按钮 → 抓大图请求与 URL 模式。
证据落盘 .../gugong_20261201/round4/。
"""
import json
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(r'd:/liuJade/scraped_data/_site_probe/gugong_20261201/round4')
STATIC_RE = re.compile(r'\.(js|css|png|jpg|jpeg|gif|svg|ico|woff2?|ttf|map|mp4|mp3)(\?|$)', re.I)
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/125 Safari/537.36 JadeResearchBot/1.0')
UUID = '34804ae30947472ebd627b3ae0b8dc2c'  # 白玉夔龙佩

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
                     'body': body[:12000]})
    print(f'  [XHR] {resp.request.method} {status} {url[:150]}', flush=True)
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

        page.goto(f'https://digicol.dpm.org.cn/cultural/detail?id={UUID}&source=0&page=1',
                  timeout=60000, wait_until='domcontentloaded')
        page.wait_for_timeout(9000)

        # 直接在页面上下文调用 _detail.showBigImage (iframe 点击易超时)
        try:
            page.evaluate(
                "_detail.showBigImage('12d15581531e465a9a1adef411518fe6',"
                "'白玉夔龙佩','故00083982','玉石器','战国')")
            print('  [+] _detail.showBigImage 已调用', flush=True)
        except Exception as e:
            print(f'  [!] showBigImage 调用失败: {str(e)[:120]}', flush=True)
        page.wait_for_timeout(9000)

        for i, pg in enumerate(ctx.pages):
            print(f'  [page{i}] {pg.url[:160]}', flush=True)

        with open(OUT / 'capture.jsonl', 'w', encoding='utf-8') as f:
            for c in captured:
                f.write(json.dumps(c, ensure_ascii=False) + '\n')
        page.screenshot(path=str(OUT / 'after_click.png'), full_page=False)
        print(f'[*] 捕获 {len(captured)} 条, 已存 {OUT}', flush=True)
        browser.close()


if __name__ == '__main__':
    main()
