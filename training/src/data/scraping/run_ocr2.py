#!/usr/bin/env python3
"""
古玉鉴真 — 《中国出土玉器全集》OCR 回填 v2 (RapidOCR + 300 DPI)

v1 (run_ocr.py, EasyOCR @80 DPI 底部35%) 教训:
- 80 DPI 下文字笔画抗锯齿成灰, EasyOCR 中文识别差, 179 条结果多为乱码
- 只处理了 179/3934 条即中断

v2 改进:
- 从源 PDF 按 300 DPI 重渲染页面 (文字放大 3.75x)
- 布局感知: 先降采样检测黑底照片方位 (左/上/整页), 裁出文字区再 OCR
- 整页浅底照片 (无独立文字区) 跳过 OCR, 保持待OCR确认
- RapidOCR (PP-OCR 模型, ONNX Runtime, CPU)
- checkpoint 每 100 条存盘, 可中断续跑
- 只处理 annotation_confidence < 5 的图书记录 (人工确认的不动)

用法:
    cd training
    python -m data.scraping.run_ocr2            # 全量续跑
    python -m data.scraping.run_ocr2 --limit 10 # 测试
"""

import argparse
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image

# 复用博物馆爬虫的标准年代映射 (西周/东周→C 春秋近似映射, 项目无西周独立类)
sys.path.insert(0, str(Path(__file__).resolve().parent / 'spiders'))
from era_map import map_era_zh, is_approx_era_zh  # noqa: E402

JSONL_FILE = Path(r"D:\liuJade\annotation_data\genuine.jsonl")
PDF_DIR = Path(r"D:\联想备份1\backup 2025Jan\中国出土玉器全集")
CHECKPOINT_FILE = Path(r"D:\liuJade\annotation_data\ocr2_checkpoint.json")
DPI = 300
LAYOUT_DETECT_WIDTH = 1200  # 布局检测用降采样宽度

# ── 解析器 (与 run_ocr.py 同源, 微调) ──

def parse_era(text):
    """标准年代映射 (era_map.map_era_zh); 无命中返回 None → 保持待OCR确认。"""
    return map_era_zh(text)


def parse_material(text):
    for pat, mat in [
        (r'白玉|羊脂', '和田白玉'), (r'青玉', '和田青玉'), (r'碧玉', '和田碧玉'),
        (r'青花', '和田青花'), (r'翡翠|翠玉', '翡翠（翠玉）'), (r'岫[岩玉]', '岫玉'),
        (r'玛瑙', '玛瑙'), (r'水晶', '水晶'), (r'独山', '独山玉'),
        (r'绿松|松石', '绿松石'), (r'琥珀|蜜蜡', '琥珀'),
    ]:
        if re.search(pat, text):
            return mat
    return None


def parse_dimensions(text):
    dims = {}
    for pat, key in [
        (r'高\s*(\d+[\.\d]*)', 'height'), (r'长\s*(\d+[\.\d]*)', 'length'),
        (r'宽\s*(\d+[\.\d]*)', 'width'), (r'厚\s*(\d+[\.\d]*)', 'thickness'),
        (r'(?:直径|射径|口径)\s*(\d+[\.\d]*)', 'diameter'),
    ]:
        m = re.search(pat, text)
        if m:
            try:
                dims[key] = float(m.group(1))
            except ValueError:
                pass
    return dims if dims else None


def parse_artifact_name(text):
    m = re.search(r'(?:\d+[\.\、\s]+)?(?P<name>玉\S{1,18})', text)
    if m:
        return re.sub(r'[，。；、]$', '', m.group('name'))
    lines = [l.strip() for l in text.split('\n') if len(l.strip()) > 2]
    return lines[0][:25] if lines else None


def parse_collection(text):
    m = re.search(r'(?:收藏单位|收藏|现藏|藏)[：:\s]*(?P<u>[^\n]{3,40})', text)
    if m:
        return m.group('u').strip().strip('。，,;；')
    m = re.search(r'(?P<u>[^\n]{2,20}(?:博物馆|研究所|考古所|文物局|文管所|博物院|文物工作站))', text)
    if m:
        return m.group('u').strip().strip('。，,;；')
    return None


def generate_product_name(era_name, material, artifact_name):
    if not artifact_name:
        return None
    name = re.sub(r'[（(].*?[）)]', '', artifact_name).strip()
    if era_name and material:
        return f"{era_name}{material}{name}"
    return name


# ── 布局检测 (复用 split_page 的思路, 但返回文字区 bbox) ──

def detect_text_bbox(rgb_arr):
    """返回 (text_bbox, layout) 或 (None, layout)。text_bbox=(x0,y0,x1,y1)。"""
    arr = rgb_arr
    h, w = arr.shape[:2]
    black = (arr[:, :, 0] < 30) & (arr[:, :, 1] < 30) & (arr[:, :, 2] < 30)
    black_pct = black.mean()

    if black_pct < 0.001:
        # 浅底整页照片: 无独立文字区
        gray = arr.mean(axis=2)
        if gray.mean() < 170 and (arr.min(axis=2) < 200).mean() > 0.5:
            return None, 'full-page-light'
        # 纯文字页: 整页即文字
        return (0, 0, w, h), 'text-only'

    left = black[:, :w // 2].mean()
    right = black[:, w // 2:].mean()
    top = black[:h // 2, :].mean()
    bot = black[h // 2:, :].mean()

    if left > right * 1.5:
        # 左图右文
        col_profile = black.mean(axis=0)
        mid = w // 3
        right_half = col_profile[mid:]
        if len(right_half) > 0 and right_half.max() > 0.001:
            drop_pt = mid + np.argmax(right_half < col_profile[mid:].max() * 0.2)
            split_x = drop_pt if drop_pt > mid + 50 else w // 2
        else:
            split_x = w // 2
        return (max(0, split_x - 20), 0, w, h), 'left-right'
    if top > bot * 1.5:
        # 上图下文
        row_profile = black.mean(axis=1)
        mid = h // 3
        bot_half = row_profile[mid:]
        if len(bot_half) > 0 and bot_half.max() > 0.001:
            drop_pt = mid + np.argmax(bot_half < row_profile[mid:].max() * 0.2)
            split_y = drop_pt if drop_pt > mid + 50 else h // 2
        else:
            split_y = h // 2
        return (0, max(0, split_y - 20), w, h), 'top-bottom'
    # 混合: 黑区外接框外的最大余白侧即文字区
    cols = np.where(black.any(axis=0))[0]
    rows = np.where(black.any(axis=1))[0]
    if len(cols) == 0 or len(rows) == 0:
        return (0, 0, w, h), 'unknown'
    c0, c1 = cols[0], cols[-1]
    r0, r1 = rows[0], rows[-1]
    right_gap = w - c1
    bot_gap = h - r1
    if right_gap > bot_gap and right_gap > w * 0.2:
        return (c1 + 5, 0, w, h), 'unknown-right'
    if bot_gap > h * 0.2:
        return (0, r1 + 5, w, h), 'unknown-bottom'
    return (0, 0, w, h), 'unknown'


# ── 条目页判别 (2026-12-07 实测校准) ──
# 条目页头部结构: 品名(玉...) → 时代 → 尺寸(长X厘米) → 出土/现藏
# 卷首概述页 (散文) / 扉页 / 版权页 无此结构, 跳过以免时代误配
# 实测: p28 "玉柄形器/西周/长4.7、厚0.4厘米/...出土,现藏于..."
#       p30 "玉刀/Blade/龙山文化/长54.6,宽10、厚0.4厘米/...现藏于..."

# 品名行: 纯汉字短行 (玉戈/项饰/玉柄形器; 英文名行与散文长句被排除)
NAME_HEAD_RE = re.compile(r'^[一-鿿]{1,12}$')
# 时代行: 与 era_map.ERA_MAP_ZH 同源 (西周→C 近似映射已含);
# 不用裸单字 (金/明/清/元/秦/殷) 防品名如「金缕玉衣」误配
ERA_HEAD_RE = re.compile(
    r'新石器|文化期|良渚|红山|紅山|龙山|龍山|仰韶|马家窑|馬家窯|齐家|齊家'
    r'|石峡|石峽|凌家滩|凌家灘|大汶口|河姆渡|马家浜|馬家浜|崧泽|崧澤|石家河'
    r'|兴隆洼|興隆洼|興隆窪|裴李岗|裴李崗|陶寺|客省庄|客省莊|商代|商朝'
    r'|殷墟|妇好|二里头|二裏頭|二里頭|偃师|春秋|西周|東周|东周'
    r'|周(?:時代|时代|代|朝)|战国|戰國|戦国|曾侯乙|秦(?:代|朝|汉)'
    r'|西汉|西漢|东汉|東漢|汉代|漢代|漢時|汉时|前漢|後漢|后汉|南越|楽浪'
    r'|三国|三國|魏晋|魏晉|南北朝|北魏|南朝|北齐|北齊|北周|六朝|晉|晋'
    r'|唐(?:代|朝)|宋(?:代|朝)|北宋|南宋|辽(?:代|朝)|遼(?:代|朝)'
    r'|金(?:代|朝)|元(?:代|朝)|明(?:代|朝)|清(?:代|朝)|民国|民國')
DIMS_HEAD_RE = re.compile(r'(?:长|宽|高|厚|直径|射径|口径|复原长)(?:约)?\s*\d')
PROVENANCE_HEAD_RE = re.compile(r'出土|现藏|藏于|收藏单位')


def classify_entry(lines):
    """返回 (is_entry, head_lines)。head_lines = 前 10 行。"""
    head = [l.strip() for l in lines[:10] if l.strip()]
    if len(head) < 3:
        return False, head
    # 品名行: 前 2 行内纯汉字短行 (英文名行允许出现在品名与时代之间)
    has_name = any(NAME_HEAD_RE.match(l) for l in head[:2])
    if not has_name:
        return False, head
    # 时代行: 前 6 行内 (跳过第 1 行品名, 防品名含时代字误配)
    has_era = any(ERA_HEAD_RE.search(l) for l in head[1:6])
    if not has_era:
        return False, head
    # 尺寸或出土地/收藏单位: 前 10 行内
    has_dims = any(DIMS_HEAD_RE.search(l) for l in head[:10])
    has_prov = any(PROVENANCE_HEAD_RE.search(l) for l in head[:10])
    if not (has_dims or has_prov):
        return False, head
    return True, head


def parse_entry_head(head):
    """从条目头部行解析字段 (只信头部, 防散文误配)。"""
    era = None
    era_approx = False
    for l in head[1:6]:
        era = parse_era(l)
        if era:
            era_approx = is_approx_era_zh(l)
            break
    name = None
    for l in head[:2]:
        m = NAME_HEAD_RE.match(l)
        if m:
            name = m.group(0).strip()
            break
    material = None
    dims = None
    collection = None
    for l in head[:10]:
        if not material:
            material = parse_material(l)
        if not dims:
            dims = parse_dimensions(l)
        if not collection:
            collection = parse_collection(l)
    return era, era_approx, name, material, dims, collection


# ── 主流程 ──

def load_records():
    records = []
    with open(JSONL_FILE, 'r', encoding='utf-8') as f:
        for line in f:
            if line.strip():
                records.append(json.loads(line))
    return records


def save_records(records):
    tmp = JSONL_FILE.with_suffix('.tmp')
    with open(tmp, 'w', encoding='utf-8') as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')
    tmp.replace(JSONL_FILE)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--limit', type=int, default=None, help='仅处理前 N 条待OCR记录 (测试)')
    args = ap.parse_args()

    import fitz
    from rapidocr_onnxruntime import RapidOCR

    sys.stdout.reconfigure(encoding='utf-8', errors='replace')

    checkpoint = {}
    if CHECKPOINT_FILE.exists():
        checkpoint = json.loads(CHECKPOINT_FILE.read_text(encoding='utf-8'))
    processed_cp = checkpoint.get('processed_ids', [])
    print(f"checkpoint: 已处理 {len(processed_cp)} 条")

    records = load_records()
    targets = [
        (i, r) for i, r in enumerate(records)
        if '出土玉器全集' in str(r.get('source_detail', ''))
        and r.get('annotation_confidence', 1) < 5
        and r.get('source_pdf') and r.get('source_page')
    ]
    print(f"待 OCR 目标: {len(targets)} 条 (总记录 {len(records)})")

    engine = RapidOCR()
    print("RapidOCR 就绪")

    pdf_cache = {}
    updated = 0
    skipped_photo = 0
    skipped_prose = 0
    no_text = 0
    failed = 0
    done = 0
    t0 = time.time()

    for idx, (i, rec) in enumerate(targets):
        if args.limit and idx >= args.limit:
            print(f"(达到 --limit {args.limit}, 停止)")
            break
        rid = rec.get('source_pdf', '') + '#' + str(rec.get('source_page'))
        if rid in processed_cp:
            continue
        try:
            # 扉页/版权页跳过 (实测 p1-2 为书名页+版权页, CIP 主题词会误配时代)
            if int(rec['source_page']) <= 2:
                processed_cp.append(rid)
                done += 1
                continue
            pdf_path = PDF_DIR / rec['source_pdf']
            if pdf_path not in pdf_cache:
                if not pdf_path.exists():
                    print(f"  ⚠ PDF 缺失: {rec['source_pdf']}")
                    failed += 1
                    continue
                pdf_cache[pdf_path] = fitz.open(str(pdf_path))
            doc = pdf_cache[pdf_path]
            page_num = int(rec['source_page']) - 1
            if page_num < 0 or page_num >= doc.page_count:
                failed += 1
                continue
            page = doc[page_num]
            pix = page.get_pixmap(dpi=DPI)
            img = Image.frombytes('RGB', (pix.width, pix.height), pix.samples)
            arr = np.array(img)

            # 布局检测 (降采样)
            scale = LAYOUT_DETECT_WIDTH / arr.shape[1]
            small = np.array(Image.fromarray(arr).resize(
                (LAYOUT_DETECT_WIDTH, int(arr.shape[0] * scale)), Image.LANCZOS))
            text_bbox, layout = detect_text_bbox(small)
            if text_bbox is None:
                skipped_photo += 1
                done += 1
                processed_cp.append(rid)
                continue
            # bbox 还原到原尺寸
            inv = arr.shape[1] / LAYOUT_DETECT_WIDTH
            x0 = int(text_bbox[0] * inv)
            y0 = int(text_bbox[1] * inv)
            x1 = int(text_bbox[2] * inv)
            y1 = int(text_bbox[3] * inv)
            text_img = img.crop((x0, y0, x1, y1))

            # 超大文字区按 2400px 高切条 OCR (det 模型内缩不丢小字)
            tw, th = text_img.size
            ocr_lines = []
            y = 0
            while y < th:
                strip = text_img.crop((0, y, tw, min(y + 2400, th)))
                res, _ = engine(np.array(strip))
                if res:
                    for box, txt, conf in res:
                        ocr_lines.append(txt)
                y += 2400
            ocr_text = '\n'.join(ocr_lines).strip()

            if not ocr_text:
                no_text += 1
                done += 1
                processed_cp.append(rid)
                continue

            ocr_lines = [l for l in ocr_text.split('\n') if l.strip()]
            is_entry, head = classify_entry(ocr_lines)
            if not is_entry:
                # 卷首概述/散文页: 不配时代 (散文含各时代词, 必误配), 留待人工
                skipped_prose += 1
                rec['notes'] = str(rec.get('notes', '')) + f' [OCR2_非条目_{layout}]'
                done += 1
                processed_cp.append(rid)
                continue

            era, era_approx, name, material, dims, collection = \
                parse_entry_head(head)
            upd = {}
            if era:
                upd['era_code'], upd['era_name'] = era
            if material:
                upd['material'] = material
            if dims:
                upd['dimensions'] = dims
            if name:
                upd['artifact_name'] = name
                pn = generate_product_name(era[1] if era else None,
                                           material, name)
                if pn:
                    upd['product_name'] = pn
            if collection:
                sd = rec.get('source_detail', '')
                if '藏:' not in sd:
                    upd['source_detail'] = sd + f" 藏: {collection}"
            upd['ocr_text_snippet'] = ocr_text[:400]
            upd['annotation_confidence'] = 4
            upd['annotated_by'] = 'OCR自动标注'
            tag = f' [OCR2_{layout}' + ('_周近似' if era_approx else '') + ']'
            upd['notes'] = str(rec.get('notes', '')) + tag
            rec.update(upd)
            updated += 1

            done += 1
            processed_cp.append(rid)

        except Exception as e:
            failed += 1
            if failed <= 5:
                print(f"  ⚠ {rec.get('source_pdf','')} p{rec.get('source_page')}: {e}")

        if done % 50 == 0:
            save_records(records)
            CHECKPOINT_FILE.write_text(
                json.dumps({'processed_ids': processed_cp,
                            'updated': updated, 'done': done},
                           ensure_ascii=False),
                encoding='utf-8')
            el = time.time() - t0
            print(f"  [{done}/{len(targets)}] 更新 {updated} 条, "
                  f"{el:.0f}s, {done/el:.1f} 条/s")

    save_records(records)
    CHECKPOINT_FILE.write_text(
        json.dumps({'processed_ids': processed_cp,
                    'updated': updated, 'done': done},
                   ensure_ascii=False),
        encoding='utf-8')
    for doc in pdf_cache.values():
        doc.close()
    el = time.time() - t0
    print(f"\n完成: 处理 {done} 条, 更新 {updated}, 整页照片跳过 {skipped_photo}, "
          f"非条目页跳过 {skipped_prose}, 无文字 {no_text}, 失败 {failed} "
          f"(耗时 {el:.0f}s)")


if __name__ == '__main__':
    main()
