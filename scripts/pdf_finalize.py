"""读取排版后 PDF 的目标页码；写书签和元数据；回读校验。供 build_book.mjs 调用。"""
import json
import re
import sys
import unicodedata
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, FloatObject, NameObject, NullObject

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def normalize(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value or ""))


def present(sample, haystack):
    """Chrome 可能把常用字写成部首码位，比对时让部首码位匹配任何字，这个问题单独报告。
    抽样段落跨页时，提取出的文字中间会夹着下一页的书眉和页码（“以色巴勒斯坦4列仍在”），
    所以精确比对不上时，再允许段落中间夹一段不超过 20 个字符的插入，其余文字仍须逐字对上。"""
    chars = [f"(?:{re.escape(ch)}|[\u2e80-\u2fdf])" for ch in normalize(sample)]
    if re.search("".join(chars), haystack):
        return True
    return any(re.search("".join(chars[:k]) + ".{1,20}?" + "".join(chars[k:]), haystack)
               for k in range(2, len(chars) - 1))


def page_index(reader):
    return {page.indirect_reference.idnum: number for number, page in enumerate(reader.pages, 1)}


def open_text(path):
    """按坐标读 PDF 里实际印出来的字，用来确认链接框下面真有注码。"""
    try:
        import pypdfium2
    except ImportError:
        raise SystemExit("缺 pypdfium2：注释跳转要按实际印出的注码定位和核对，请先 pip install pypdfium2")
    return pypdfium2.PdfDocument(str(path))


class Printed:
    def __init__(self, path):
        self.doc, self.cache = open_text(path), {}

    def text(self, number, rect):
        if number not in self.cache:
            self.cache[number] = self.doc[number - 1].get_textpage()
        x0, y0, x1, y1 = rect
        return re.sub(r"[\s\u2060]", "", self.cache[number].get_text_bounded(x0 - 1, y0 - 1, x1 + 1, y1 + 1) or "")

    def page(self, number):
        return normalize(self.doc[number - 1].get_textpage().get_text_range()).replace("\u2060", "")

    def is_mark(self, name, number, rect):
        """指向 note-…-12 的框里要印着 [12]；指回 ref-…-12 的框里要印着 12."""
        k = name.rsplit("-", 1)[1]
        return (f"[{k}]" if name.startswith("note-") else f"{k}.") in self.text(number, rect)


def drop_ghost_links(writer, printed):
    """Chrome 在分页处会给同一个链接多画一个框，留在前一页或后一页，下面没有字，有的还在纸外。点到会乱跳，拿它定位也会错页。
    注释链接的框里没有对应注码的、别的站内链接框里一个字都没有的，都删掉。返回删掉的个数。"""
    dropped = 0
    for number, page in enumerate(writer.pages, 1):
        annots = page.get("/Annots")
        if not annots:
            continue
        keep, seen = ArrayObject(), set()
        for ref in annots.get_object():
            annot = ref.get_object()
            dest = annot.get("/Dest") or (annot.get("/A") or {}).get("/D")
            if isinstance(dest, str):
                name, rect = dest.lstrip("/"), [float(v) for v in annot["/Rect"]]
                good = printed.is_mark(name, number, rect) if name.startswith(("ref-", "note-")) else bool(printed.text(number, rect))
                same = (name, *(round(v) for v in rect))      # 同一位置重画一遍的也只留一个
                if not good or same in seen:
                    dropped += 1
                    continue
                seen.add(same)
            keep.append(ref)
        page[NameObject("/Annots")] = keep
    return dropped


def link_index_pages(writer):
    """索引里的 ixp:123 改成跳到第 123 页的站内链接。返回 (个数, 超出末页的个数)。
    正文改短以后，上一次算的索引页码可能超出末页；这时先指到末页、报出来，让流程走完，好重新算索引。"""
    count = stale = 0
    for page in writer.pages:
        for ref in page.get("/Annots") or []:
            annot = ref.get_object()
            uri = str((annot.get("/A") or {}).get("/URI", ""))
            if uri.startswith("ixp:"):
                number = int(uri[4:])
                stale += number > len(writer.pages)
                target = writer.pages[min(number, len(writer.pages)) - 1]
                del annot[NameObject("/A")]
                annot[NameObject("/Dest")] = ArrayObject([target.indirect_reference, NameObject("/XYZ"), NullObject(), FloatObject(float(target.mediabox.top)), NullObject()])
                count += 1
    return count, stale


def link_places(reader):
    """每个 #ref- / #note- 链接画在哪里：目标名 → [(页码, 矩形, 注释对象)]，按页码、从上到下排。"""
    placed = {}
    for number, page in enumerate(reader.pages, 1):
        for annot in page.get("/Annots", []) or []:
            annot = annot.get_object()
            dest = annot.get("/Dest") or (annot.get("/A") or {}).get("/D")
            if isinstance(dest, str) and dest.lstrip("/").startswith(("ref-", "note-")):
                placed.setdefault(dest.lstrip("/"), []).append((number, [float(v) for v in annot["/Rect"]], annot))
    for places in placed.values():
        places.sort(key=lambda p: (p[0], -p[1][3]))
    return placed


def anchor_places(reader):
    """注号和注释的真实位置。Chrome 把跳转落点定在元素上方一截，元素在页首时会落到前一页，所以不用它的落点：
    正文注号的位置就是“指向注释的链接”所在处，注释的位置就是条首“指回正文的链接”所在处。"""
    placed = link_places(reader)
    result = {}
    for name, places in placed.items():
        kind, key = name.split("-", 1)
        result[("note-" if kind == "ref" else "ref-") + key] = places[0][:2]
    return result, placed


def fix_note_links(writer):
    """把落点改到真实位置（上方留三行左右），并把链接的点击范围放大一圈，手机上好点。"""
    anchors, placed = anchor_places(writer)
    root = writer.root_object
    dests = root.get("/Dests")
    dests = dests.get_object() if dests is not None else None
    if anchors and dests is None:
        raise ValueError("PDF 里没有 /Dests，注释落点没法校正")
    for name, (number, rect) in anchors.items():
        page = writer.pages[number - 1]
        top = min(float(page.mediabox.top), rect[3] + 56)
        dests[NameObject("/" + name)] = ArrayObject([page.indirect_reference, NameObject("/XYZ"), NullObject(), FloatObject(top), NullObject()])
    for places in placed.values():
        for _, (x0, y0, x1, y1), annot in places:
            annot[NameObject("/Rect")] = ArrayObject([FloatObject(round(v, 2)) for v in (x0 - 2.5, y0 - 3, x1 + 2.5, y1 + 3)])


def check_note_links(reader, printed):
    """逐条核对：正文注号 → 注释 → 正文注号，来回都落在对的页、对的高度。返回 (来回都通的条数, 问题)。
    位置以成品里实际印着注码的地方为准（printed 按坐标读字），不能拿链接框自己证明自己：
    以前就是这样把 75 处跳到前一页的当成通过了。"""
    anchors, placed = anchor_places(reader)
    ghosts = [f"{name} 在第 {number} 页的链接框里没有对应的注码" for name, places in placed.items()
              for number, rect, _ in places if not printed.is_mark(name, number, rect)]
    index = {page.indirect_reference.idnum: number for number, page in enumerate(reader.pages, 1)}
    dests = reader.trailer["/Root"].get("/Dests", {})
    dests = dests.get_object() if dests else {}

    def lands(name):
        dest = dests.get("/" + name)
        if dest is None or name not in anchors:
            return False
        dest = dest.get_object()
        number, rect = anchors[name]
        return index.get(dest.raw_get(0).idnum if hasattr(dest, "raw_get") else list.__getitem__(dest, 0).idnum) == number and 0 <= float(dest[3]) - rect[3] <= 80

    good, problems = 0, ghosts
    for name in sorted(k for k in placed if k.startswith("note-")):
        ref = "ref-" + name[len("note-"):]
        if len(placed[name]) != 1 or len(placed.get(ref, [0])) != 1:
            problems.append(f"{name} 的链接框不是正好一个")
        elif ref not in placed:
            problems.append(f"{name} 没有回正文的链接")
        elif not lands(name):
            problems.append(f"{name} 跳到注释时落点不对")
        elif not lands(ref):
            problems.append(f"{name} 跳回正文时落点不对")
        else:
            good += 1
    return good, problems


def page_map(pdf_path, sections_path):
    reader = PdfReader(pdf_path)
    sections = json.loads(Path(sections_path).read_text(encoding="utf-8"))
    destinations = reader.named_destinations
    outlines = {}

    def walk(items):
        for item in items:
            if isinstance(item, list):
                walk(item)
            else:
                outlines.setdefault(normalize(item.title), []).append(reader.get_destination_page_number(item) + 1)

    walk(reader.outline)
    result = {}
    for section in sections:
        dest = destinations.get(section["id"]) or destinations.get("/" + section["id"])
        if dest is not None:
            page = reader.get_destination_page_number(dest) + 1
        else:
            matches = outlines.get(normalize(section["title"]), [])
            if len(matches) != 1:
                raise ValueError(f"找不到唯一的章节目标：{section['id']} {matches}")
            page = matches[0]
        text = normalize(reader.pages[page - 1].extract_text())
        if not present(section["shortTitle"], text):
            raise ValueError(f"目标页上没有章节标题：{section['id']}（第 {page} 页）")
        result[section["id"]] = page
    pages = list(result.values())
    if pages != sorted(set(pages)):
        raise ValueError("章节页码没有严格递增")
    print(json.dumps(result, ensure_ascii=False))


def fonts_report(reader):
    resources, unembedded = 0, set()
    seen = set()
    for page in reader.pages:
        res = page.get("/Resources")
        fonts = res.get_object().get("/Font") if res else None
        if not fonts:
            continue
        for ref in fonts.get_object().values():
            key = getattr(ref, "idnum", id(ref))
            if key in seen:
                continue
            seen.add(key)
            resources += 1
            font = ref.get_object()
            base = str(font.get("/BaseFont", "?"))
            if font.get("/Subtype") == "/Type3":
                continue
            descendants = font.get("/DescendantFonts")
            target = descendants.get_object()[0].get_object() if descendants else font
            descriptor = target.get("/FontDescriptor")
            descriptor = descriptor.get_object() if descriptor else {}
            if not any(k in descriptor for k in ("/FontFile", "/FontFile2", "/FontFile3")):
                unembedded.add(base)
    return resources, sorted(unembedded)


def finalize(source, target, config_path):
    config = json.loads(Path(config_path).read_text(encoding="utf-8"))
    reader = PdfReader(source)
    writer = PdfWriter()
    writer.clone_document_from_reader(reader)
    writer.root_object.pop(NameObject("/Outlines"), None)
    printed = Printed(source)
    links_dropped = drop_ghost_links(writer, printed)
    fix_note_links(writer)
    index_links, stale_index_links = link_index_pages(writer)
    note_pages = {name: places[0][0] for name, places in link_places(writer).items() if name.startswith("ref-")}
    starts = [e["page"] for e in config["outline"] if e["page"] > 0] + [len(reader.pages) + 1]
    lost, children = [], 0
    for entry in config["outline"]:
        page = entry["page"]  # 负数表示从末尾数，封底用 -1
        parent = writer.add_outline_item(entry["title"], page - 1 if page > 0 else len(reader.pages) + page, is_open=False)
        # 章内附录短文做成二级书签：在本章范围内找印着“栏目名＋题目”的那一页（“►深入了解：某文”是互见，不算）
        end = min((s for s in starts if s > page), default=len(reader.pages) + 1)
        for child in entry.get("children", []):
            if child.get("notes"):
                at = note_pages.get(child["notes"])
            else:
                flat = lambda s: re.sub(r"[-\u2010\u2011\ufffe\u0002]", "", s)      # 西文标题在连字符处换行时，读出的文字会丢掉连字符
                pattern = re.compile(r"(?<!►)" + re.escape(flat(normalize(child["kicker"]))) + r"[：:]?" + re.escape(flat(normalize(child["title"]))))
                at = next((n for n in range(page, end) if pattern.search(flat(printed.page(n)))), None)
            if at is None:
                lost.append(child["title"])
                continue
            writer.add_outline_item(child["title"], at - 1, parent=parent)
            children += 1
    writer.add_metadata(config["metadata"])
    writer.root_object[NameObject("/PageMode")] = NameObject("/UseOutlines")
    with open(target, "wb") as stream:
        writer.write(stream)

    final = PdfReader(target)
    if len(final.pages) != len(reader.pages) or sum(not isinstance(x, list) for x in final.outline) != len(config["outline"]):
        raise ValueError("页数或书签数量不一致")
    links_before = sum(len(p.get("/Annots", []) or []) for p in reader.pages)
    links_after = sum(len(p.get("/Annots", []) or []) for p in final.pages)
    if links_before - links_dropped != links_after:
        raise ValueError("收尾时丢失了链接")

    texts = [p.extract_text() or "" for p in final.pages]
    blank, sparse = [], []
    for number, text in enumerate(texts, 1):
        size = len(normalize(text))
        if number == 1 or (config.get("hasBackCover") and number == len(texts)):  # 封面和封底可能全是图
            continue
        has_image = bool(final.pages[number - 1].images) if size == 0 else False
        if size == 0 and not has_image:
            blank.append(number)
        elif 0 < size < 80:
            sparse.append([number, size])
    resources, unembedded = fonts_report(final)
    note_links, note_problems = check_note_links(final, Printed(target))
    joined = normalize("".join(texts))
    radicals = len(re.findall(r"[\u2e80-\u2fdf]", "".join(texts)))
    missing = [t for t in config.get("expectBlocks", []) if not present(t, joined)]
    print(json.dumps({
        "pages": len(final.pages), "bookmarks": sum(not isinstance(x, list) for x in final.outline), "childBookmarks": children, "childBookmarksLost": lost,
        "links": links_after, "ghostLinksDropped": links_dropped, "indexLinks": index_links, "staleIndexLinks": stale_index_links,
        "noteLinksChecked": note_links, "noteLinkProblems": note_problems,
        "blankPages": blank, "sparsePages": sparse, "replacementCharacters": joined.count("�"),
        "pendingMarkersInPdf": joined.count("【原文待核】"), "fontResources": resources,
        "unembeddedFonts": unembedded, "radicalCharsInPdfText": radicals, "sampleBlocksMissingFromPdf": missing[:20],
        "sampleBlocksChecked": len(config.get("expectBlocks", [])),
        "bytes": Path(target).stat().st_size,
    }, ensure_ascii=False))


if __name__ == "__main__":
    command = sys.argv[1]
    if command == "page-map":
        page_map(*sys.argv[2:])
    elif command == "finalize":
        finalize(*sys.argv[2:])
    else:
        raise SystemExit("需要 page-map 或 finalize")
