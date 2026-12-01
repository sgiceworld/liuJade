#!/usr/bin/env python3
"""
古玉鉴真 — 故宫数字文物库第五轮探测 (2026-12-01)

本轮: 打开 iView 大图查看器, 捕获全部网络请求 (含图片), 找全分辨率
大图 URL 模式。证据落盘 .../gugong_20261201/round5/。
"""
import json
import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(r'd:/liuJade/scraped_data/_site_probe/gugong_20261201/round5')
JS_CSS_RE = re.compile(r'\.(js|css|woff2?|ttf|map)(\?|$)', re.I)
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/125 Safari/537.36 JadeResearchBot/1.0')
IMG_ID = '12d15581531e465a9a1adef411518fe6'

captured = []


def on_response(resp):
    url = resp.url
    if JS_CSS_RE.search(url):
        return
    try:
        status = resp.status
    except Exception:
        status = -1
    captured.append({'method': resp.request.method, 'url': url, 'status': status})
    print(f'  [NET] {resp.request.method} {status} {url[:160]}', flush=True)


def main():
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True,
                                    args=['--proxy-server=direct://'])
        ctx = browser.new_context(user_agent=UA, viewport={'width': 1440, 'height': 900})
        page = ctx.new_page()
        page.on('response', on_response)

        page.goto(f'https://digicol.dpm.org.cn/iView?id={IMG_ID}&v=1',
                  timeout=60000, wait_until='domcontentloaded')
        page.wait_for_timeout(12000)

        (OUT / 'page.html').write_text(page.content(), encoding='utf-8')
        with open(OUT / 'capture.jsonl', 'w', encoding='utf-8') as f:
            for c in captured:
                f.write(json.dumps(c, ensure_ascii=False) + '\n')
        print(f'[*] 捕获 {len(captured)} 条, 已存 {OUT}', flush=True)
        browser.close()


if __name__ == '__main__':
    main()
