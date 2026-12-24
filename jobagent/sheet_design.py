"""How the sheet looks: widths, colours, borders. Raise VERSION to apply a changed design once more."""
VERSION = 3

WIDTH = {"Done": 55, "Job Role": 250, "Job Link": 85, "Place": 145, "Job Type": 100, "Package": 150, "About Company Role": 370, "Products Supported": 220,
         "New Resume Link": 100, "New Cover Letter Link": 105, "Match Score": 65, "Gaps": 370, "Status": 125, "Date Found": 95, "Job ID": 100,
         "Applied Date": 95, "Notes": 220, "Region": 180}
HIDDEN = ("Job ID", "Region")                       # needed by the app and for sorting, not for reading
CENTRED = ("Done", "Job Link", "Job Type", "New Resume Link", "New Cover Letter Link", "Match Score", "Status", "Date Found", "Applied Date")
RUN_WIDTH = [130, 90, 90, 120, 75, 90, 520, 90, 90]
ADD_WIDTH = [430, 330, 430, 130]
COMPANY_WIDTH = [190, 380, 520, 130, 110]
RESULT = {"Added": ("#D9F0DF", "#1E6B36"), "Paste": ("#FFE9C7", "#8A5200"), "Waiting": ("#E3EEFB", "#1F4E8C")}      # by first word
STATUS = {"New": ("#E3EEFB", "#1F4E8C"), "Ready to Apply": ("#D9F0DF", "#1E6B36"), "Needs Review": ("#FFE9C7", "#8A5200"),
          "Applied": ("#E4DFF7", "#4B3A94"), "Interview": ("#1E6B36", "#FFFFFF"), "Rejected": ("#EDEDED", "#6B6B6B"), "Skipped": ("#EDEDED", "#6B6B6B")}
NAVY, WHITE, TEXT, GREY, LINE, BLUE = "#0B2A6F", "#FFFFFF", "#262626", "#8C8C8C", "#DADDE3", "#1155CC"
LINK_COLUMNS = ("Job Link", "New Resume Link", "New Cover Letter Link")


def rgb(h):
    return {k: int(h[i:i + 2], 16) / 255 for k, i in (("red", 1), ("green", 3), ("blue", 5))}


def colour(h):
    return {"rgbColor": rgb(h)}


def area(sheet, r1=None, r2=None, c1=0, c2=None):
    out = {"sheetId": sheet, "startColumnIndex": c1}
    return out | {k: v for k, v in (("startRowIndex", r1), ("endRowIndex", r2), ("endColumnIndex", c2)) if v is not None}


def style(rng, fields, **fmt):
    return {"repeatCell": {"range": rng, "cell": {"userEnteredFormat": fmt}, "fields": f"userEnteredFormat({fields})"}}


def size(sheet, dim, a, b, pixels, **more):
    return {"updateDimensionProperties": {"range": {"sheetId": sheet, "dimension": dim, "startIndex": a, "endIndex": b},
                                          "properties": {"pixelSize": pixels, **more}, "fields": ",".join(["pixelSize", *more])}}


def basics(sheet, widths, frozen=0, hidden=()):
    """Navy header, readable text, thin lines, column widths: the same for every tab."""
    last = len(widths)
    return [
        {"updateSheetProperties": {"properties": {"sheetId": sheet, "gridProperties": {"frozenRowCount": 1, "frozenColumnCount": frozen, "hideGridlines": True}},
                                   "fields": "gridProperties(frozenRowCount,frozenColumnCount,hideGridlines)"}},
        style(area(sheet, 1, None, 0, last), "textFormat(fontFamily,fontSize,foregroundColorStyle),wrapStrategy,verticalAlignment,padding",
              textFormat={"fontFamily": "Arial", "fontSize": 10, "foregroundColorStyle": colour(TEXT)}, wrapStrategy="WRAP", verticalAlignment="TOP",
              padding={"top": 7, "bottom": 7, "left": 8, "right": 8}),
        style(area(sheet, 0, 1, 0, last), "backgroundColorStyle,textFormat,wrapStrategy,verticalAlignment,horizontalAlignment,padding",
              backgroundColorStyle=colour(NAVY), textFormat={"fontFamily": "Arial", "fontSize": 10, "bold": True, "foregroundColorStyle": colour(WHITE)},
              wrapStrategy="WRAP", verticalAlignment="MIDDLE", horizontalAlignment="LEFT", padding={"top": 6, "bottom": 6, "left": 8, "right": 8}),
        {"updateBorders": {"range": area(sheet, 1, None, 0, last), "innerHorizontal": {"style": "SOLID", "colorStyle": colour(LINE)}}},
        size(sheet, "ROWS", 0, 1, 44)] + [size(sheet, "COLUMNS", i, i + 1, w, hiddenByUser=i in hidden) for i, w in enumerate(widths)]


def rule(ranges, kind, value, text=None, back=None):
    fmt = {"textFormat": {"foregroundColorStyle": colour(text)}} if text else {}
    fmt |= {"backgroundColorStyle": colour(back)} if back else {}
    return {"ranges": ranges, "booleanRule": {"condition": {"type": kind, "values": [{"userEnteredValue": str(value)}]}, "format": fmt}}


def with_rules(sheet, out, rules, old_rules):
    drop = [{"deleteConditionalFormatRule": {"sheetId": sheet, "index": 0}} for _ in range(old_rules)]
    return drop + out + [{"addConditionalFormatRule": {"index": i, "rule": r}} for i, r in enumerate(rules)], len(rules)


def job_tab(sheet, columns, statuses, old_rules=0):
    """The main tab, Applied and Skipped look the same. Returns (requests, number of colour rules)."""
    column = lambda c, first=1: area(sheet, first, None, columns.index(c), columns.index(c) + 1)
    out = basics(sheet, [WIDTH[c] for c in columns], frozen=2, hidden=[columns.index(c) for c in HIDDEN])
    out += [style(column(c, 0), "horizontalAlignment", horizontalAlignment="CENTER") for c in CENTRED]
    out += [style(column(c), "textFormat.bold", textFormat={"bold": True}) for c in ("Job Role", "Match Score", "Status")]
    out += [style(column(c), "textFormat(foregroundColorStyle,underline)", textFormat={"foregroundColorStyle": colour(BLUE), "underline": True}) for c in LINK_COLUMNS]
    out.append({"setDataValidation": {"range": column("Status"), "rule": {"condition": {"type": "ONE_OF_LIST", "values": [{"userEnteredValue": s} for s in statuses]}, "showCustomUi": True}}})
    rules = [rule([column("Status")], "TEXT_EQ", s, text, back) for s, (back, text) in STATUS.items()]
    score = [column("Match Score")]
    rules += [rule(score, "NUMBER_GREATER_THAN_EQ", 80, "#1E6B36", "#D9F0DF"), rule(score, "NUMBER_GREATER_THAN_EQ", 1, "#8A5200", "#FFF3DC")]
    rules += [rule([column(c) for c in ("Job Type", "Package", "Products Supported")], "TEXT_EQ", t, GREY) for t in ("Not mentioned", "Not stated")]
    return with_rules(sheet, out, rules, old_rules)


def add_tab(sheet, old_rules=0):
    """Fixed row height, so a pasted job text does not make its row a page high."""
    out = basics(sheet, ADD_WIDTH) + [size(sheet, "ROWS", 1, 500, 46), style(area(sheet, 1, None, 0, 2), "wrapStrategy", wrapStrategy="CLIP")]
    return with_rules(sheet, out, [rule([area(sheet, 1, None, 2, 3)], "TEXT_STARTS_WITH", w, text, back) for w, (back, text) in RESULT.items()], old_rules)


def company_tab(sheet, old_rules=0):
    out = basics(sheet, COMPANY_WIDTH) + [style(area(sheet, 1, None, 0, 1), "textFormat.bold", textFormat={"bold": True}), style(area(sheet, 1, None, 1, 2), "wrapStrategy", wrapStrategy="CLIP")]
    result = [area(sheet, 1, None, 2, 3)]
    rules = [rule(result, kind, words, text, back) for kind, words, (back, text) in (
        ("TEXT_CONTAINS", "in your list", RESULT["Added"]), ("TEXT_STARTS_WITH", "Waiting", RESULT["Waiting"]), ("TEXT_STARTS_WITH", "Can't", RESULT["Paste"]),
        ("TEXT_STARTS_WITH", "Paste", RESULT["Paste"]), ("TEXT_STARTS_WITH", "No job list", RESULT["Paste"]))]
    return with_rules(sheet, out, rules, old_rules)


def runs_tab(sheet):
    return basics(sheet, RUN_WIDTH)
