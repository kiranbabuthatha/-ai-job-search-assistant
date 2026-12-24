"""Editable Word versions of the same content. The PDF is the exact layout; the DOCX is a close match."""
import io
import re

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor
from PIL import Image, ImageDraw

from .render import TPL, clean_title, contact_items, signature

NAVY, SKY, GREY = RGBColor(0x00, 0x2B, 0x7F), RGBColor(0x56, 0xAC, 0xF2), RGBColor(0x3E, 0x3E, 0x3E)
CENTER = WD_ALIGN_PARAGRAPH.CENTER


def _run(p, text, size=8.25, color=GREY, font="PT Sans", bold=False):
    r = p.add_run(text)
    r.font.size, r.font.color.rgb, r.font.name, r.bold = Pt(size), color, font, bold
    r._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), font)
    return r


def _md(p, text, size=8.25):
    for i, part in enumerate(re.split(r"\*\*(.+?)\*\*", text)):
        if part:
            _run(p, part, size, bold=i % 2 == 1)


def _para(parent, before=0, after=0, line=None, align=None):
    p = parent.add_paragraph()
    f = p.paragraph_format
    f.space_before, f.space_after = Pt(before), Pt(after)
    f.line_spacing = Pt(line) if line else 1.0
    if align is not None:
        p.alignment = align
    return p


def _link(p, url, size):
    rel = p.part.relate_to(url, "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink", is_external=True)
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), rel)
    link.append(_run(p, url, size)._element)
    p._p.append(link)


def _contact(p, c, size):
    for n, (text, link) in enumerate(contact_items(c)):
        if n:
            _run(p, "  •  ", size)
        _link(p, link, size) if link else _run(p, text, size)


def _line_below(p):
    borders, b = OxmlElement("w:pBdr"), OxmlElement("w:bottom")
    for k, v in (("val", "single"), ("sz", "5"), ("space", "3"), ("color", "002B7F")):
        b.set(qn(f"w:{k}"), v)
    borders.append(b)
    # Word expects paragraph properties in a fixed order: borders come before tabs, spacing and alignment.
    pPr = p._p.get_or_add_pPr()
    after = [c for c in pPr if c.tag in {qn(f"w:{t}") for t in ("shd", "tabs", "suppressAutoHyphens", "spacing", "ind", "contextualSpacing", "jc", "rPr")}]
    after[0].addprevious(borders) if after else pPr.append(borders)


def _document(margin_x, top, bottom):
    d = Document()
    s = d.sections[0]
    s.page_width, s.page_height = Pt(595.3), Pt(841.9)
    s.left_margin = s.right_margin = Pt(margin_x)
    s.top_margin, s.bottom_margin = Pt(top), Pt(bottom)
    d.styles["Normal"].font.name = "PT Sans"
    d.styles["Normal"].font.size = Pt(8.25)
    return d


def _photo():
    img = Image.open(TPL / "assets/photo.jpg").convert("RGB")
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).ellipse((0, 0, *img.size), fill=255)
    img.putalpha(mask)
    out = io.BytesIO()
    img.save(out, "PNG")
    out.seek(0)
    return out


def resume_docx(r, path, photo=False):
    """photo: the photo layout, with its fixed page break. Otherwise the text simply flows."""
    d = _document(29.8, 22, 14)
    width = 595.3 - 2 * 29.8

    def heading(text, before=9):
        p = _para(d, before, 2.5, align=CENTER)
        p.paragraph_format.keep_with_next = True
        _run(p, text, 11.4, NAVY, "Volkhov")
        _line_below(p)
        return p

    def entry(e, before):
        for n, (left, right, size, color) in enumerate([(e["org"], e["place"], 11.4, SKY), (e["title"], e["dates"], 9.5, NAVY)]):
            p = _para(d, 0 if n else before)
            p.paragraph_format.keep_with_next = True
            p.paragraph_format.tab_stops.add_tab_stop(Pt(width), WD_TAB_ALIGNMENT.RIGHT)
            _run(p, left, size, color)
            _run(p, f"\t{right}", 9.5)
        for b in e.get("bullets", []):
            p = _para(d, line=11.3)
            p.paragraph_format.left_indent, p.paragraph_format.first_line_indent = Pt(10.7), Pt(-8.2)
            p.paragraph_format.tab_stops.add_tab_stop(Pt(10.7))
            _run(p, "•\t")
            _md(p, b)

    first = d.paragraphs[0] if d.paragraphs else d.add_paragraph()
    first.alignment, first.paragraph_format.space_after = CENTER, Pt(2 if photo else 0)
    if photo:
        first.add_run().add_picture(_photo(), width=Pt(69.8))
    _run(_para(d, align=CENTER) if photo else first, r["name"], 14, NAVY, "Volkhov", True)
    _run(_para(d, align=CENTER), r["headline"], 11.4, SKY)
    _contact(_para(d, align=CENTER), r["contact"], 8.25)
    heading("Summary", 6)
    _md(_para(d, line=11.3), r["summary"])
    heading("Skills")
    for g in r["skills"]:
        p = _para(d, 2.5)
        _run(p, g["title"] + ":", 9.5, SKY)
        if g.get("inline"):
            _run(p, " ")
        else:
            p = _para(d, line=10.1)
        _run(p, " | ".join(g["items"]))
    for page in (1, 2) if photo else (1,):
        p = heading("Experience")
        p.paragraph_format.page_break_before = page == 2
        for n, e in enumerate(x for x in r["experience"] if not photo or x["page"] == page):
            entry(e, 0 if n == 0 else 5)
    if r.get("achievements"):
        heading("Key Achievements")
        t = d.add_table(rows=1, cols=len(r["achievements"]))
        t.alignment = WD_TABLE_ALIGNMENT.CENTER
        for cell, a in zip(t.rows[0].cells, r["achievements"]):
            first = cell.paragraphs[0]
            first.paragraph_format.space_after = Pt(1)
            _run(first, a["title"], 9.5, NAVY)
            _md(_para(cell, line=10.1), a["text"])
    heading("Education")
    for n, e in enumerate(r["education"]):
        entry(e, 0 if n == 0 else 4)
    heading("Languages")
    p = _para(d)
    for n, l in enumerate(r["languages"]):
        _run(p, ("        " if n else "") + l["name"] + "  ", 9.5, NAVY)
        _run(p, l["level"] + "  ")
        if photo:
            _run(p, "●" * l["dots"], 7, NAVY)
            _run(p, "●" * (5 - l["dots"]), 7, RGBColor(0xE4, 0xE4, 0xE4))
    d.core_properties.author, d.core_properties.title = signature(r), "CV"
    d.save(path)


def letter_docx(r, job, paragraphs, date_text, path):
    d = _document(62, 56, 50)
    p = d.paragraphs[0] if d.paragraphs else d.add_paragraph()
    p.alignment = CENTER
    _run(p, r["name"], 14, NAVY, "Volkhov", True)
    p = _para(d, 2, 16, align=CENTER)
    _contact(p, r["contact"], 8.5)
    _line_below(p)
    _run(_para(d, 0, 10, align=WD_ALIGN_PARAGRAPH.RIGHT), ", ".join(x for x in ((r["contact"].get("location") or "").split(",")[0], date_text) if x), 10.5)
    _run(_para(d), job.company, 10.5)
    _run(_para(d, 12, 12), f"Application for {clean_title(job.title)}", 10.5, NAVY, bold=True)
    for text in ["Dear Hiring Team,"] + paragraphs:
        _md(_para(d, 0, 9, 15.5), text, 10.5)
    p = _para(d, 0, 0, 15.5)
    _run(p, "Kind regards,", 10.5).add_break()
    _run(p, signature(r), 10.5)
    d.core_properties.author, d.core_properties.title = signature(r), "Cover letter"
    d.save(path)


def docx_text(path):
    d = Document(path)
    return "\n".join([p.text for p in d.paragraphs] + [p.text for t in d.tables for c in t.rows[0].cells for p in c.paragraphs])
