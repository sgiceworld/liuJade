#!/usr/bin/env python3
"""
古玉鉴真 — 故宫数字文物库 (digicol.dpm.org.cn) 探测 (2026-12-01)

背景: 2026-09-28 探测时 dpm.org.cn 全站 HTTPError; 今日首页已恢复,
/collection/jade/ 404, 真身入口为 digicol.dpm.org.cn (首页链接)。
本脚本: 有头/无头 Playwright 直连 (国内站, --no-proxy-server) 开首页,
抓 XHR 挖藏品列表 API, 尝试点玉器分类, 证据落盘
scraped_data/_site_probe/gugong_20261201/。

用法: python scripts/probe_gugong.py [--headed]
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(r'd:/liuJade/scraped_data/_site_probe/gugong_20261201')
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
    captured.append({'method': resp.request.method, 'url': url,
                     'status': status, 'ctype': ctype, 'body': body[:6000]})
    print(f'  [XHR] {resp.request.method} {status} {ctype[:24]:24s} {url[:140]}', flush=True)


def try_click(page, texts, timeout_ms=5000):
    for t in texts:
        for sel in (f'text={t}', f'a:has-text("{t}")', f'li:has-text("{t}")',
                    f'div:has-text("{t}")', f'span:has-text("{t}")'):
            try:
                loc = page.locator(sel)
                n = loc.count()
                if n == 0:
                    continue
                for i in range(min(n, 25)):
                    el = loc.nth(i)
                    try:
                        if not el.is_visible():
                            continue
                        box = el.bounding_box()
                        if box and box['width'] < 1200 and box['height'] < 200:
                            el.click(timeout=timeout_ms)
                            print(f'  [+] clicked {sel} (text={t})', flush=True)
                            return True
                    except Exception:
                        continue
            except Exception:
                continue
    return False


def main():
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    ap = argparse.ArgumentParser()
    ap.add_argument('--headed', action='store_true')
    args = ap.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    print(f'=== gugong digicol (headed={args.headed}) ===', flush=True)
    with sync_playwright() as p:
        # 国内站直连: Windows 系统代理(Clash 7890)即使没开也会被
        # Chromium 读取, --no-proxy-server 无效, 必须 --proxy-server=direct://
        browser = p.chromium.launch(headless=not args.headed,
                                    args=['--proxy-server=direct://'])
        ctx = browser.new_context(user_agent=UA, viewport={'width': 1440, 'height': 900})
        page = ctx.new_page()
        page.on('response', on_response)

        try:
            page.goto('https://digicol.dpm.org.cn/', timeout=60000,
                      wait_until='domcontentloaded')
        except Exception as e:
            print(f'  [!] goto 失败: {e}', flush=True)
            browser.close()
            return
        page.wait_for_timeout(7000)
        print(f'  title: {page.title()}', flush=True)

        # 首页链接清单 (含 玉/藏 字样的)
        links = page.eval_on_selector_all(
            'a', 'els => els.map(e => ({t: (e.innerText||"").trim().slice(0,30), h: e.href}))')
        seen = set()
        for l in links:
            k = (l['t'], l['h'])
            if k in seen or not l['t']:
                continue
            seen.add(k)
            if re.search(r'玉|藏品|文物|馆藏|收藏|典藏', l['t']) or 'collection' in l['h'].lower():
                print(f'  [link] {l["t"]:24s} {l["h"][:120]}', flush=True)

        # 点玉器分类
        clicked = try_click(page, ['玉器', '玉石', '玉类', '玉'])
        page.wait_for_timeout(8000)

        # 滚动触发懒加载
        for _ in range(6):
            page.mouse.wheel(0, 1500)
            page.wait_for_timeout(1200)

        # 翻页
        try:
            nxt = page.locator('text=下一页').first
            if nxt.count() > 0 and nxt.is_visible():
                nxt.click(timeout=6000)
                print('  [+] 点击下一页', flush=True)
                page.wait_for_timeout(6000)
        except Exception:
            pass

        with open(OUT / 'capture.jsonl', 'w', encoding='utf-8') as f:
            for c in captured:
                f.write(json.dumps(c, ensure_ascii=False) + '\n')
        (OUT / 'page.html').write_text(page.content(), encoding='utf-8')
        page.screenshot(path=str(OUT / 'page.png'), full_page=False)
        print(f'[*] 捕获 {len(captured)} 条 XHR, 已存 {OUT}', flush=True)
        browser.close()


if __name__ == '__main__':
    main()
