import io
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import SimpleDocTemplate, Paragraph


def render(title, text):
    pdfmetrics.registerFont(TTFont("DejaVu", str(Path(__file__).with_name("DejaVuSans.ttf"))))
    out = io.BytesIO()
    doc = SimpleDocTemplate(out, pagesize=A4, title=title, author="ВвОТ",
                            leftMargin=54, rightMargin=54, topMargin=85, bottomMargin=65)

    def frame(c, _):
        c.setFont("DejaVu", 9)
        c.setFillColor(HexColor("#3356b1"))
        c.drawString(60, 793, "К О Н С П Е К Т    /    Л Е К Ц И Я")
        c.setStrokeColor(HexColor("#bdccee"))
        c.line(60, 780, 535, 780)
        c.drawRightString(535, 38, "ВвОТ    /    %02d" % c.getPageNumber())

    def para(s, size, leading, color):
        return Paragraph(escape(s), ParagraphStyle("main", fontName="DejaVu", fontSize=size,
                         leading=leading, textColor=HexColor(color), spaceAfter=14))

    story = [para(title, 23, 31, "#18326d")]
    story.extend(para(line.strip(), 11, 17, "#19283e") for line in text.splitlines() if line.strip())
    doc.build(story, onFirstPage=frame, onLaterPages=frame)
    return out.getvalue()
