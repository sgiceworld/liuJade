#!/usr/bin/env python3
"""
古玉鉴真 — 故宫数字文物库第三轮探测 (2026-12-01)

本轮: 在真实页面调用 todetail(uuid,'1') 观察详情页形态 (导航/popup/XHR),
捕获详情 API 与请求参数。证据落盘 .../gugong_20261201/round3/。
"""
import json
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(r'd:/liuJade/scraped_data/_site_probe/gugong_20261201/round3')
STATIC_RE = re.compile(r'\.(js|css|png|jpg|jpeg|gif|svg|ico|woff2?|ttf|map|mp4|mp3)(\?|$)', re.I)
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/125 Safari/537.36 JadeResearchBot/1.0')

captured = []
UUID = '34804ae30947472ebd627b3ae0b8dc2c'  # 白玉夔龙佩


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
    print(f'  [XHR] {resp.request.method} {status} {url[:130]}', flush=True)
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
        page.wait_for_timeout(7000)

        # 直接调用 todetail (真实页面函数)
        try:
            page.evaluate(f"todetail('{UUID}','1')")
            print(f'  [+] todetail({UUID}) 已调用', flush=True)
        except Exception as e:
            print(f'  [!] todetail 调用失败: {str(e)[:100]}', flush=True)
        page.wait_for_timeout(9000)

        # 所有页面 (可能 popup)
        for i, pg in enumerate(ctx.pages):
            print(f'  [page{i}] {pg.url[:160]}', flush=True)
        cur = page.url
        print(f'  [cur] {cur[:160]}', flush=True)

        # 详情页 HTML 落盘 (若已跳转)
        (OUT / 'page.html').write_text(page.content(), encoding='utf-8')
        for i, pg in enumerate(ctx.pages):
            if pg is not page:
                (OUT / f'page{i}.html').write_text(pg.content(), encoding='utf-8')
        with open(OUT / 'capture.jsonl', 'w', encoding='utf-8') as f:
            for c in captured:
                f.write(json.dumps(c, ensure_ascii=False) + '\n')
        print(f'[*] 捕获 {len(captured)} 条, 已存 {OUT}', flush=True)
        browser.close()


if __name__ == '__main__':
    main()
