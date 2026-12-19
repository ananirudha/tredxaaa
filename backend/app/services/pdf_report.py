"""A small, dependency-free PDF writer for plain-text reports (Helvetica, A4, paginated).

Text is encoded as Windows-1252 (the standard fonts' WinAnsiEncoding); characters outside it
are replaced with "?", so the output is always a valid PDF.
"""

import textwrap
from dataclasses import dataclass, field

PAGE_WIDTH, PAGE_HEIGHT = 595, 842
MARGIN = 50
LINE = 14


@dataclass
class Report:
    title: str
    lines: list[tuple[str, str]] = field(default_factory=list)  # (style, text)

    def heading(self, text: str) -> None:
        self.lines.append(("gap", ""))
        self.lines.append(("bold", text))

    def text(self, text: str, width: int = 92) -> None:
        for paragraph in (text or "").splitlines() or [""]:
            for chunk in textwrap.wrap(paragraph, width) or [""]:
                self.lines.append(("normal", chunk))

    def field(self, label: str, value: str | None) -> None:
        self.text(f"{label}: {value if value else 'Not provided'}")

    def small(self, text: str) -> None:
        for chunk in textwrap.wrap(text, 105) or [""]:
            self.lines.append(("small", chunk))


def _escape(text: str) -> bytes:
    data = text.encode("cp1252", errors="replace")
    return data.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def render(report: Report) -> bytes:
    styles = {"normal": (b"F1", 10), "bold": (b"F2", 11), "small": (b"F1", 8), "title": (b"F2", 16)}
    rows: list[tuple[str, str]] = [("title", report.title), ("gap", ""), *report.lines]
    pages: list[list[bytes]] = [[]]
    y = PAGE_HEIGHT - MARGIN
    for style, text in rows:
        step = LINE + 8 if style == "title" else (LINE // 2 if style == "gap" else LINE)
        if y - step < MARGIN:
            pages.append([])
            y = PAGE_HEIGHT - MARGIN
        y -= step
        if style == "gap":
            continue
        font, size = styles[style]
        pages[-1].append(
            b"BT /" + font + b" %d Tf %d %d Td (" % (size, MARGIN, y) + _escape(text) + b") Tj ET"
        )
    total = len(pages)
    for number, page in enumerate(pages, start=1):
        footer = f"Page {number} of {total}"
        page.append(
            b"BT /F1 8 Tf %d %d Td (" % (MARGIN, MARGIN - 20) + _escape(footer) + b") Tj ET"
        )

    objects: list[bytes] = []
    page_ids = [5 + 2 * i for i in range(total)]
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    kids = b" ".join(b"%d 0 R" % i for i in page_ids)
    objects.append(b"<< /Type /Pages /Kids [" + kids + b"] /Count %d >>" % total)
    font = b"<< /Type /Font /Subtype /Type1 /BaseFont /%s /Encoding /WinAnsiEncoding >>"
    objects.append(font % b"Helvetica")
    objects.append(font % b"Helvetica-Bold")
    for i, page in enumerate(pages):
        content = b"\n".join(page)
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] " % (PAGE_WIDTH, PAGE_HEIGHT)
            + b"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents %d 0 R >>"
            % (page_ids[i] + 1)
        )
        objects.append(b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream")

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for index, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % index + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return bytes(out)
